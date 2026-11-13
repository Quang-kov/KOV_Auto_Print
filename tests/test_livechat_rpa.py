"""Offline graph contracts; not an ElevenLabs runtime or LLM behavior evaluation."""
import json
import unittest
from pathlib import Path
from scripts.build_livechat_rpa import SOURCES, TOOL_NAMES, build_workflow, defaults, tool_candidates
from scripts.bind_rpa_workflow import bind_workflow
from scripts.build_contracts import build, render_tools

ROOT = Path(__file__).parents[1]


def evaluate(expression, state):
    kind = expression['type']
    if kind == 'dynamic_variable': return state.get(expression['name'])
    if kind in {'string_literal', 'boolean_literal'}: return expression['value']
    if kind == 'and_operator': return all(evaluate(item, state) for item in expression['children'])
    if kind == 'or_operator': return any(evaluate(item, state) for item in expression['children'])
    left, right = evaluate(expression['left'], state), evaluate(expression['right'], state)
    equal = type(left) is type(right) and left == right
    if kind == 'eq_operator': return equal
    if kind == 'neq_operator': return not equal
    raise AssertionError('Unknown expression ' + kind)


class LivechatRPATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = json.loads((ROOT / 'integration/livechat-rpa-v0.1.15/workflow.source.json').read_text(encoding='utf-8-sig'))
        cls.graph, cls.changed = build_workflow(cls.source)
        cls.labels = {n.get('label'): key for key, n in cls.graph['nodes'].items() if n.get('label')}
        cls.base = {**defaults(), 'human_required': False, 'completion_ready': False,
            'support_outcome': 'NONE', 'business_industry': 'RETAIL', 'issue_domain': 'TECHNICAL',
            'rpa_pilot_enabled': True, 'rpa_candidate': True}

    def routes(self, label, **changes):
        nid = self.labels.get(label, 'node_rpa_v015_' + label.lower())
        state = {**self.base, **changes}
        for eid in self.graph['nodes'][nid]['edge_order']:
            edge = self.graph['edges'][eid]
            condition = edge['forward_condition']
            if condition['type'] == 'unconditional' or (
                    condition['type'] == 'expression' and evaluate(condition['expression'], state)):
                target = self.graph['nodes'][edge['target']]
                return target.get('label', edge['target'])
        return None

    def test_preserve_original_edges_and_other_nodes(self):
        for key, value in self.source['edges'].items(): self.assertEqual(self.graph['edges'][key], value)
        changed = {self.labels[label] for label in SOURCES}
        self.assertEqual(set(self.changed), changed)
        for key, value in self.source['nodes'].items():
            if key not in changed: self.assertEqual(self.graph['nodes'][key], value)
        self.assertEqual(len(self.graph['nodes']), 44)
        self.assertEqual(len(self.graph['edges']), 124)

    def test_no_new_dangling_edges_or_order_ids(self):
        for key, node in self.graph['nodes'].items():
            for eid in node['edge_order']:
                self.assertIn(eid, self.graph['edges'])
                if eid.startswith('edge_rpa_v015_'):
                    self.assertEqual(self.graph['edges'][eid]['source'], key)
                elif self.graph['edges'][eid]['source'] != key:
                    # Three stale edge_order references already exist in the source export.
                    self.assertIn(eid, self.source['nodes'][key]['edge_order'])
                    self.assertEqual(self.source['edges'][eid]['source'], self.graph['edges'][eid]['source'])
        for edge in self.graph['edges'].values():
            self.assertIn(edge['source'], self.graph['nodes'])
            self.assertIn(edge['target'], self.graph['nodes'])

    def test_candidate_intake_precedes_old_remote_handoff(self):
        for source in SOURCES: self.assertEqual(self.routes(source), 'RPA_PRINTER_INTAKE')

    def test_prior_human_terminal_and_nonretail_block_intake(self):
        for extra in [{'human_required': True}, {'completion_ready': True},
                      {'support_outcome': 'RESOLVED_BY_AI'}, {'business_industry': 'FNB'},
                      {'issue_domain': 'BUSINESS'}, {'rpa_job_id': 'job_existing'},
                      {'rpa_suppressed': True}, {'rpa_candidate': False}]:
            self.assertNotEqual(self.routes('RETAIL', **extra), 'RPA_PRINTER_INTAKE')

    def test_boolean_strings_or_numbers_never_enable_pilot(self):
        for flag in [False, 'true', 'True', 1, None]:
            self.assertNotEqual(self.routes('RETAIL', rpa_pilot_enabled=flag), 'RPA_PRINTER_INTAKE')

    def test_missing_model_or_windows_stays_in_intake(self):
        self.assertIsNone(self.routes('RPA_PRINTER_INTAKE'))
        self.assertIsNone(self.routes('RPA_PRINTER_INTAKE', rpa_intake_ready=True,
            rpa_printer_model='KV804', rpa_connection_type='USB', rpa_customer_consent=True,
            rpa_app_answered=True))

    def test_all_intake_facts_and_consent_required(self):
        valid = {'rpa_intake_ready': True, 'rpa_customer_consent': True,
            'rpa_printer_model': 'KV804', 'rpa_connection_type': 'USB', 'rpa_platform': 'WINDOWS',
            'rpa_windows_version': 'WINDOWS_11_X64', 'rpa_app_answered': True}
        self.assertEqual(self.routes('RPA_PRINTER_INTAKE', **valid), 'node_rpa_v015_rpa_prepare_remote')
        for key in ['rpa_intake_ready', 'rpa_customer_consent', 'rpa_app_answered']:
            self.assertIsNone(self.routes('RPA_PRINTER_INTAKE', **{**valid, key: False}))

    def test_decline_and_explicit_person_routes(self):
        self.assertEqual(self.routes('RPA_PRINTER_INTAKE', rpa_intake_decision='DECLINED'), 'RPA_DECLINED_RETURN')
        for decision in ['UNSUPPORTED', 'HUMAN']:
            self.assertEqual(self.routes('RPA_PRINTER_INTAKE', rpa_intake_decision=decision), 'RPA_HUMAN_FALLBACK')

    def test_prepare_requires_actual_remote_scope(self):
        valid = {'rpa_remote_ready': True, 'rpa_readiness': 'READY',
            'rpa_execution_mode': 'windows_remote', 'rpa_execution_scope': 'ultraviewer_remote'}
        self.assertEqual(self.routes('RPA_PREPARE_ROUTER', **valid), 'node_rpa_v015_rpa_start_job')
        for extra in [{'rpa_remote_ready': 'true'}, {'rpa_readiness': 'UNAVAILABLE'},
                      {'rpa_execution_mode': 'windows_local'}, {'rpa_execution_scope': 'worker_machine'}]:
            self.assertEqual(self.routes('RPA_PREPARE_ROUTER', **{**valid, **extra}), 'RPA_HUMAN_FALLBACK')

    def test_pending_job_monitors_without_restarting(self):
        valid = {'rpa_execution_mode': 'windows_remote', 'rpa_execution_scope': 'ultraviewer_remote'}
        for status in ['QUEUED', 'INSTALLING_APP', 'INSTALLING_DRIVER', 'WAITING_PRINT_CONFIRMATION']:
            self.assertEqual(self.routes('RPA_JOB_ROUTER', **valid, rpa_job_status=status), 'RPA_JOB_MONITOR')
            self.assertIsNone(self.routes('RPA_JOB_MONITOR', **valid, rpa_job_status=status))

    def test_customer_confirmation_and_remote_scope_required(self):
        valid = {'rpa_job_status': 'COMPLETED', 'rpa_physical_print_verified': True,
            'rpa_execution_mode': 'windows_remote', 'rpa_execution_scope': 'ultraviewer_remote'}
        self.assertEqual(self.routes('RPA_JOB_ROUTER', **valid), 'RPA_SUCCESS_RETURN')
        for extra in [{'rpa_physical_print_verified': False}, {'rpa_physical_print_verified': 'true'},
                      {'rpa_execution_mode': 'simulation'}, {'rpa_execution_scope': 'worker_machine'}]:
            self.assertNotEqual(self.routes('RPA_JOB_ROUTER', **{**valid, **extra}), 'RPA_SUCCESS_RETURN')

    def test_failed_status_and_cancel_routes(self):
        for status in ['FAILED', 'NEED_HUMAN']:
            self.assertEqual(self.routes('RPA_JOB_MONITOR', rpa_job_status=status), 'RPA_HUMAN_FALLBACK')
        self.assertEqual(self.routes('RPA_JOB_MONITOR', rpa_job_status='CANCELLED'), 'RPA_DECLINED_RETURN')
        self.assertEqual(self.routes('RPA_JOB_MONITOR', rpa_job_status='CANCELLED', rpa_handoff_requested=True), 'RPA_HUMAN_FALLBACK')

    def test_control_error_does_not_release_pending_job(self):
        self.assertIsNone(self.routes('RPA_JOB_MONITOR', rpa_job_status='INSTALLING_DRIVER', rpa_control_failed=True))
        self.assertIsNone(self.routes('RPA_JOB_MONITOR', rpa_job_status='INSTALLING_DRIVER', rpa_handoff_requested=True, rpa_cancel_requested=True))

    def test_person_requested_after_completed_keeps_human_priority(self):
        self.assertEqual(self.routes('RPA_JOB_MONITOR', rpa_job_status='COMPLETED', rpa_handoff_requested=True), 'RPA_HUMAN_FALLBACK')

    def test_intake_tools_cannot_assign_backend_readiness_or_credentials(self):
        node = self.graph['nodes'][self.labels['RPA_PRINTER_INTAKE']]
        updates = node['conversation_config']['agent']['prompt']['built_in_tools']['update_state']['params']['updates']
        names = {item['variable_name'] for item in updates}
        for protected in ['remote_session_ref', 'rpa_remote_ready', 'rpa_request_key', 'rpa_job_id', 'ultraviewer_password']:
            self.assertNotIn(protected, names)

    def test_success_reuses_existing_post_support_without_resolving_early(self):
        node = self.graph['nodes'][self.labels['RPA_SUCCESS_RETURN']]
        updates = node['conversation_config']['agent']['prompt']['built_in_tools']['update_state']['params']['updates']
        values = {u['variable_name']: u['expression']['value'] for u in updates}
        self.assertEqual(values['support_outcome'], 'NONE')
        self.assertIs(values['completion_ready'], False)
        self.assertEqual(self.routes('RPA_SUCCESS_RETURN', rpa_candidate=False), 'SAY_POST_SUPPORT_CHECK')

    def test_six_tools_have_bound_ids_and_no_raw_credentials(self):
        candidates = tool_candidates()
        self.assertEqual([t['tool_config']['name'] for t in candidates], list(TOOL_NAMES))
        for tool in candidates:
            api = tool['tool_config']['api_schema']
            props = (api.get('request_body_schema') or {}).get('properties', {})
            self.assertNotIn('ultraviewer_password', props)
            self.assertNotIn('ultraviewer_id', props)
            if 'conversation_id' in props:
                self.assertEqual(props['conversation_id']['dynamic_variable'], 'support_conversation_id')
        start = candidates[1]['tool_config']['api_schema']['request_body_schema']['properties']
        self.assertEqual(start['idempotency_key']['dynamic_variable'], 'rpa_request_key')

    def test_bind_requires_six_real_distinct_ids(self):
        bindings = {name: 'tool_fixture_' + str(i) for i, name in enumerate(TOOL_NAMES)}
        bound = bind_workflow(self.graph, bindings)
        self.assertNotIn('REPLACE_PREPARE_PRINTER_RPA_TOOL_ID', json.dumps(bound))
        for bad in [{}, {**bindings, TOOL_NAMES[0]: 'REPLACE_TOOL_ID'},
                    {**bindings, TOOL_NAMES[0]: bindings[TOOL_NAMES[1]]}]:
            with self.assertRaises(ValueError): bind_workflow(self.graph, bad)

    def test_render_rejects_insecure_origin_and_bearer_literal(self):
        for origin in ['http://example.com', 'https://user:pass@example.com', 'https://example.com/path']:
            with self.assertRaises(ValueError): render_tools(tool_candidates(), origin, 'secret_fixture')
        with self.assertRaises(ValueError): render_tools(tool_candidates(), 'https://example.com', 'Bearer raw-token')

    def test_openapi_prepare_and_worker_proof_contract(self):
        _, schema = build()
        self.assertEqual(schema['info']['version'], '0.1.16')
        prepare = schema['paths']['/v1/rpa/prepare']['post']
        self.assertEqual(prepare['security'], [{'agent_auth': []}])
        props = schema['paths']['/v1/worker/claim']['post']['requestBody']['content']['application/json']['schema']['properties']
        self.assertIn('profile_sha256', props)
        self.assertIn('remote_runtime_ready', props)

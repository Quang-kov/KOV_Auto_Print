"""Build the direct-capture variant after confirming no live credential handler exists."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
from scripts.build_livechat_rpa import (POLICY, TOOL_NAMES as OLD_NAMES, build_workflow,
    defaults, tool_candidates, eq, all_of, llm_update)
from scripts.build_capture_tool import DIRECTORY, capture_tool
from scripts.bind_rpa_workflow import bind_workflow
from scripts.build_contracts import render_tools

TOOL_NAMES = ('capture_remote_access', *OLD_NAMES)
POLICY16 = POLICY.replace('V0.1.15', 'V0.1.16').replace(
    'Never copy ID/password into update_state, issue summaries, contact_phone, prompts, replies or tools. '
    'Trusted channel intake must capture the credentials into an encrypted backend session bound to support_conversation_id. '
    'The prepare tool retrieves its opaque reference from the backend.',
    'Never copy ID/password into update_state, issue summaries, contact_phone, persistent prompts or replies. '
    'Only the dedicated capture_remote_access tool may receive the transient exact customer-supplied ID/password. '
    'Do not pass credentials to prepare/start/status/resume/cancel/confirm or any other tool. '
    'During RPA_PRINTER_INTAKE, after explicit remote-access permission, call capture_remote_access once. '
    'Its immutable conversation_id comes from system__conversation_id; its response assigns support_conversation_id, '
    'rpa_session_ref and rpa_access_captured. Backend stores credentials encrypted with TTL. '
    'This capture creates no connection, installation or print authorization. '
    'Tool arguments may be visible in ElevenLabs logs; never claim they are automatically redacted. '
    'The prepare tool must still approve the remote execution scope.')

CAPTURE_INTAKE = '''# DIRECT CAPTURE V0.1.16 — overrides old middleware-only capture instructions
Remote access captured={{rpa_access_captured}}, capture failed={{rpa_capture_failed}}, session={{rpa_session_ref}}.
Own intake and one dedicated remote-access capture. Do not connect, install, print, hand off or close support here.
The customer may already have supplied ID/password and requested UltraViewer access in an earlier turn. Use those exact values only if the current same-customer request explicitly permits access. A request such as 'em vào UltraViewer giúp anh' with supplied credentials is access consent. General 'anh cần hỗ trợ' alone is not access consent.
If either credential is missing/ambiguous, ask only for the missing clarification, without echoing the existing credential. Never guess, generate or reuse credentials from another customer. Genuine real-person/callback requests keep Human priority and receive no capture call.
If rpa_access_captured is native false and the facts above are established, call capture_remote_access once. Its conversation_id is bound by configuration to system__conversation_id; never supply it from user text. Do not call update_state with raw credentials. The successful response alone records captured=true and assigns the opaque ref and support conversation ID.
On successful capture say only that the access information has been recorded if a response is needed; never say connected, installed or printed. Then collect the remaining model/OS/app/install-and-print consent slots. Access consent does not replace explicit automated-install/test-print consent.
On a capture webhook failure, do not retry on this turn and do not fabricate a reference. Use local update_state once with rpa_capture_failed=true and remain silent for the failure edge. If state also fails, explain briefly that recording failed and wait for a fresh turn. Never route to prepare/start with a stale reference.
If already captured, never call capture again or replace it with credentials newly guessed from context. Backend rejects changed credentials or consumed/expired replay; those require a new support case or operator handling.
The remaining intake instructions apply only to model/OS/app/automation consent and clarification. Their old statements about middleware capture are superseded by this section.
'''


def build_capture_workflow(source):
    graph, changed = build_workflow(source)
    def rewrite(value):
        if isinstance(value, dict): return {k: rewrite(v) for k, v in value.items()}
        if isinstance(value, list): return [rewrite(v) for v in value]
        if isinstance(value, str): return value.replace(POLICY, POLICY16)
        return value
    graph = rewrite(graph)
    intake_id = 'node_rpa_v015_rpa_printer_intake'
    intake = graph['nodes'][intake_id]
    prompt = intake['conversation_config']['agent']['prompt']
    old = prompt['prompt']
    old = old.replace('Own only intake for NEW receipt-printer USB installation in the pilot. Do not perform KB steps, remote clicks, credential capture, handoff, or completion tools here.',
        'Own intake for NEW receipt-printer USB installation in the pilot. Follow the dedicated capture instructions above.')
    old = old.replace('Never ask the customer to resend ID/password in chat. A missing backend session is an integration issue, not a reason to claim credentials are captured. The prepare tool looks up the one active secure session for support_conversation_id and assigns rpa_session_ref. Do not attempt a mid-conversation client update of credential/session variables or create them with update_state.',
        'Reuse a successful dedicated capture response. Never create credential/session variables with update_state. The prepare tool still checks the one active secure session for support_conversation_id.')
    prompt['prompt'] = CAPTURE_INTAKE+'\n'+old
    prompt['tool_ids'] = ['REPLACE_CAPTURE_REMOTE_ACCESS_TOOL_ID']
    tool = prompt['built_in_tools']['update_state']
    tool['params']['updates'].append(llm_update('rpa_capture_failed','boolean',
        'Native true only after the current capture_remote_access webhook FAILED/ERROR; preserve it once true. No guessing from pending status. Do not write captured=true or a session reference here.'))
    tool['assignments'].append({'dynamic_variable':'rpa_capture_failed','value_path':'updates.rpa_capture_failed'})
    ready_edge = graph['edges']['edge_rpa_v015_rpa_printer_intake_prepare_eligible']
    prior = ready_edge['forward_condition']['expression']
    ready_edge['forward_condition']['expression'] = all_of(prior,eq('rpa_access_captured',True),
        {'type':'neq_operator','left':{'type':'dynamic_variable','name':'rpa_session_ref'},
         'right':{'type':'string_literal','value':''}},eq('rpa_capture_failed',False))
    eid = 'edge_rpa_v016_capture_failed'
    graph['edges'][eid] = {'source':intake_id,'target':'node_rpa_v015_rpa_human_fallback',
        'forward_condition':{'type':'expression','label':'capture_failed','expression':eq('rpa_capture_failed',True)},
        'backward_condition':None}
    intake['edge_order'].insert(0,eid)
    return graph, changed


def candidates(): return [capture_tool(), *tool_candidates()]


def variable_defaults(): return {**defaults(),'rpa_access_captured':False,'rpa_capture_failed':False}


def render_all(origin, capture_secret_id, agent_secret_id):
    if capture_secret_id == agent_secret_id:
        raise ValueError('Use distinct capture and agent secret references')
    return [render_tools([capture_tool()],origin,capture_secret_id)[0],
            *render_tools(tool_candidates(),origin,agent_secret_id)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', default=str(DIRECTORY.parent/'livechat-rpa-v0.1.15/workflow.source.json'))
    parser.add_argument('--output-dir',default=str(DIRECTORY))
    parser.add_argument('--origin');parser.add_argument('--capture-secret-id');parser.add_argument('--agent-secret-id')
    parser.add_argument('--bindings')
    args = parser.parse_args()
    raw = Path(args.input).read_bytes();source = json.loads(raw.decode('utf-8-sig'))
    graph,changed = build_capture_workflow(source);tools = candidates()
    if any([args.origin,args.capture_secret_id,args.agent_secret_id]):
        if not all([args.origin,args.capture_secret_id,args.agent_secret_id]):
            parser.error('--origin, --capture-secret-id and --agent-secret-id are required together')
        tools = render_all(args.origin,args.capture_secret_id,args.agent_secret_id)
    if args.bindings:
        graph = bind_workflow(graph,json.loads(Path(args.bindings).read_text(encoding='utf-8-sig')),TOOL_NAMES)
    directory = Path(args.output_dir);directory.mkdir(parents=True,exist_ok=True)
    files = {'workflow.rpa-v0.1.16.candidate.json':graph,'elevenlabs-rpa-tools.candidate.json':tools,
        'capture_remote_access.candidate.json':tools[0],'dynamic-variable-defaults.json':variable_defaults(),
        'tool-bindings.example.json':{name:'REPLACE_'+name.upper()+'_TOOL_ID' for name in TOOL_NAMES},
        'change-manifest.json':{'version':'0.1.16','source_sha256':hashlib.sha256(raw).hexdigest(),
            'source_nodes':len(source['nodes']),'source_edges':len(source['edges']),
            'candidate_nodes':len(graph['nodes']),'candidate_edges':len(graph['edges']),
            'changed_existing_nodes':changed,'tool_count':7,'capture_transport':'direct_webhook_arguments',
            'capture_arguments_automatically_redacted':False,'capture_enabled_default':False,
            'remote_enabled_default':False,'elevenlabs_runtime_validated':False,'remote_runtime_validated':False}}
    for name,value in files.items():
        (directory/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (directory/'BASE_PROMPT_RPA_EXCEPTION_V016.txt').write_text(POLICY16+
        '\nThe dedicated capture instructions apply ONLY inside RPA_PRINTER_INTAKE. '
        'Global/other nodes never call capture and never store credentials.\n',encoding='utf-8')
    print(f'Capture variant built: {len(graph["nodes"])} nodes / {len(graph["edges"])} edges, seven tools. No account writes.')


if __name__ == '__main__':main()

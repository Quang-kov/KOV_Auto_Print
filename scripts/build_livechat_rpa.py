"""Build a reviewable RPA workflow from the supplied production graph; no account writes."""
import argparse
import copy
import hashlib
import json
import re
from pathlib import Path
from scripts.build_contracts import build, prop

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / 'integration/livechat-rpa-v0.1.15'
SOURCES = ('WELCOME_ROUTER', 'TECHNICAL', 'RETAIL')
TOOL_NAMES = ('prepare_printer_rpa', 'start_printer_support', 'get_printer_support_status',
              'resume_printer_support', 'cancel_printer_support', 'confirm_printer_test')

POLICY = '''# RPA V0.1.15 — NARROW REMOTE EXCEPTION
This section replaces the blanket remote=Hard Human rule ONLY for the pilot below. All other Human, credential, specialist, terminal and owner contracts remain in force.
Trusted rollout flag: {{rpa_pilot_enabled}}. Existing RPA job: {{rpa_job_id}}.
Qualify for RPA intake only when the flag is native Boolean true, RETAIL industry and TECHNICAL issue ownership are established, no valid existing Human/terminal state is active, no prior RPA job exists for this conversation, and the active request is NEW installation of a receipt printer over USB with a request to perform remote support through UltraViewer. Missing model or Windows confirmation is allowed at intake; confirmed non-KV804, Mac, LAN, label printer, repair/rollback, other remote software, Business/Tax/Template or a genuine real-person/callback request is NOT this exception.
For this qualified intent, the newest credential-bearing message confirms remote intent; it does not by itself require Human. Never copy ID/password into update_state, issue summaries, contact_phone, prompts, replies or tools. Trusted channel intake must capture the credentials into an encrypted backend session bound to support_conversation_id. The prepare tool retrieves its opaque reference from the backend. This workflow never claims that transcript text has been saved as a session.
Commit rpa_candidate=true, human_required=false, completion_ready=false, support_outcome=NONE. Keep the original concrete request (new receipt-printer installation + USB + confirmed context) in customer_issue/latest_active_issue instead of replacing it with only 'remote support'. For TECHNICAL-owned work use routing_intent=TECHNICAL and issue_domain=TECHNICAL. Remain silent; the RPA_PRINTER_INTAKE edge owns movement. Do not call transfer_to_human/support_completed or continue KB troubleshooting on this turn.
In all other cases preserve existing rules and commit rpa_candidate=false. Genuine real-person/callback/refusal/specialist conditions always retain Human priority. Never clear a previously established Human state just to enter RPA. An existing RPA job must be followed, never replaced to retry a print/install.
This is an intake exception, not execution authorization. Only a successful backend prepare response with rpa_remote_ready=true and ultraviewer_remote scope may authorize a job. Customer language may say that an automatic check will be attempted; do not say connected, installed or printed before the corresponding result.
'''

INTAKE_PROMPT = '''# FULL OVERRIDE — RPA_PRINTER_INTAKE V0.1.15
Own only intake for NEW receipt-printer USB installation in the pilot. Do not perform KB steps, remote clicks, credential capture, handoff, or completion tools here.
State: model={{rpa_printer_model}}, connection={{rpa_connection_type}}, platform={{rpa_platform}}, Windows version={{rpa_windows_version}}, app_hint={{rpa_app_installed_hint}}, consent={{rpa_customer_consent}}, ready={{rpa_intake_ready}}, decision={{rpa_intake_decision}}.
Use the complete conversation. 'Máy tính' alone does not prove Windows; an assistant's earlier Windows guess does not prove it. Do not re-ask USB if the customer already confirmed USB. The sample log has no printer model, so ask that first: 'Dạ anh, máy in hóa đơn mình cần cài là model nào ạ?'. Use the established customer pronoun.
Collect one missing slot per turn: exact printer model; Windows platform and supported version Windows 11 x64 (UNKNOWN if unconfirmed, OTHER for a different confirmed version); whether KiotViet Hardware Manager is already installed (YES/NO/UNKNOWN, accept 'không biết'); explicit consent for the automated remote installation/check and one test print. If the app question has already been answered, never repeat it; the worker still verifies the actual app. If Windows version/architecture is unknown, ask the customer to check Settings > System > About once; do not guess. A trusted device-environment integration may supply verified context, but none is shipped in this graph.
Consent wording: 'Anh đồng ý để công cụ tự động kiểm tra, cài máy in KV804 và in một bản thử trên máy của anh qua phiên UltraViewer này chứ ạ?'. Do not infer print consent from a bare acknowledgment to another question.
Never ask the customer to resend ID/password in chat. A missing backend session is an integration issue, not a reason to claim credentials are captured. The prepare tool looks up the one active secure session for support_conversation_id and assigns rpa_session_ref. Do not attempt a mid-conversation client update of credential/session variables or create them with update_state.
Save confirmed facts with local update_state, at most once per turn. rpa_app_answered records that the app question was answered, including 'không biết'. Set rpa_intake_ready=true only when KV804 + USB + explicitly confirmed Windows 11 x64 + app question answered + explicit automated-install/test-print consent are all established and decision=CONTINUE. The backend repeats execution checks.
Confirmed other model/platform/version/connection -> decision=UNSUPPORTED; explicit person/callback -> HUMAN; declined automation or wants to stop before start -> DECLINED. Do not start a job or set support_outcome=RESOLVED_BY_AI on those turns. Unknown model/OS is clarification, not automatic rejection. After a route-ready state commit remain silent for Workflow.
On this node's own update_state failure, do not retry this turn. Say only that state could not be recorded and wait for a fresh turn. Do not continue to a tool dispatch with stale fields.
'''

MONITOR_PROMPT = '''# FULL OVERRIDE — RPA_JOB_MONITOR V0.1.15
Own one already-started remote job only. Job={{rpa_job_id}}; status={{rpa_job_status}}; scope={{rpa_execution_scope}}; mode={{rpa_execution_mode}}; print_verified={{rpa_physical_print_verified}}; action={{rpa_customer_action_code}}; reason={{rpa_reason_code}}; cancel_requested={{rpa_cancel_requested}}.
Never call start/prepare or create a new session/key here. Do not run KB steps, send passwords, hand off or call support_completed directly. All job IDs and conversation IDs come from their bound dynamic variables.
On entry after start, get status once. While QUEUED/CONNECTING/CHECKING_APP/INSTALLING_APP/CHECKING_PRINTER/INSTALLING_DRIVER/PRINTING, explain briefly that processing is underway and wait. At most ONE status read per fresh customer turn, never automatic loops. A worker event does not automatically wake ElevenLabs; trusted channel middleware must poll and inject a progress event into this same conversation if proactive updates are required. Freshchat idle resolve behavior must be accounted for by that middleware.
WAITING_CUSTOMER_ACTION: ask exactly the action message supplied by the backend. Only after a fresh explicit customer confirmation use resume with the exact action code and customer_done=true; do not detach power/USB while an installation step is running.
WAITING_PRINT_CONFIRMATION: ask whether the one test page came out of the intended KV804 and is readable. Explicit yes -> confirm printed_correctly=true; no paper/wrong result -> false. A bare 'ok' without paper-result evidence is not confirmation. Never infer paper from HTTP 200, queue disappearance or installer messages.
Only backend COMPLETED + physical_print_verified=true + execution_mode=windows_remote + execution_scope=ultraviewer_remote can route to success. Simulation/local status cannot be a remote success.
If the customer requests a real person/callback while the job runs, commit rpa_handoff_requested=true then cancel the same job once. While cancel_requested=true keep waiting; do not say stopped or release to another operator until terminal. Ordinary stop/cancel keeps rpa_handoff_requested=false. CANCELLED goes to Human only when that flag is true, otherwise returns to normal support without starting another RPA job.
On the current webhook call's actual FAILED/ERROR, use local update_state once to set rpa_control_failed=true. Do not retry, fabricate success, change job ID, or start again. If a job is still nonterminal, tell the customer progress cannot currently be checked, remain here and wait for a fresh turn. On a fresh turn read this same job once; after a successful read clear rpa_control_failed with update_state. Never release a pending/uncertain job to another operator solely because a status request failed. Trusted middleware alerts the operator for reconciliation outside this workflow. If local state also fails, stop with a short truthful notice and await a fresh turn; no successful dispatch claim.
When a typed terminal edge is ready, output nothing. Existing post-support check owns the further-support question; existing HUMAN_TRIGGER_GATE owns real-person routing.
'''


def eq(name, value):
    return {'type':'eq_operator','left':{'type':'dynamic_variable','name':name},
            'right':{'type':'boolean_literal' if type(value) is bool else 'string_literal','value':value}}


def all_of(*children): return {'type':'and_operator','children':list(children)}
def any_of(*children): return {'type':'or_operator','children':list(children)}


def llm_update(name, kind, description):
    return {'type':'dynamic_variable','variable_name':name,
            'expression':{'type':'llm','value_schema':{'type':kind,'description':description}}}


def literal_update(name, value):
    return {'type':'dynamic_variable','variable_name':name,
            'expression':{'type':'boolean_literal' if type(value) is bool else 'string_literal','value':value}}


def state_tool(updates, description):
    return {'type':'system','name':'update_state','description':description,'disable_interruptions':True,
        'interruption_mode':'disable_during_tool','force_pre_tool_speech':False,'pre_tool_speech':'auto',
        'assignments':[{'dynamic_variable':u['variable_name'],'value_path':'updates.'+u['variable_name']} for u in updates],
        'tool_error_handling_mode':'auto','params':{'system_tool_type':'update_state','updates':updates}}


def scope_old_remote_rules(text):
    lines = []
    for line in text.splitlines():
        if re.search(r'remote|từ xa|UltraViewer|credential-dependent',line,re.I) and re.search(r'Hard Human|mandatory Human|human_required=true|must return true',line,re.I):
            line += ' [V0.1.15: qualified RPA intake under the NARROW REMOTE EXCEPTION is excluded; explicit person/callback and all other cases keep this rule.]'
        lines.append(line)
    return '\n'.join(lines)


def build_workflow(source):
    workflow = copy.deepcopy(source)
    by_label = {n.get('label'):k for k,n in workflow['nodes'].items() if n.get('label')}
    changed = []
    for label in SOURCES:
        node = workflow['nodes'][by_label[label]]
        prompt = node['conversation_config']['agent']['prompt']
        field = 'prompt' if prompt.get('prompt') else 'additional_prompt'
        owner = prompt if field=='prompt' else node
        owner[field] = POLICY + '\n' + scope_old_remote_rules(owner.get(field) or '')
        tool = prompt['built_in_tools']['update_state']
        tool['description'] = POLICY + '\n' + scope_old_remote_rules(tool['description'])
        for update in tool['params']['updates']:
            if not update or update['expression'].get('type')!='llm': continue
            schema = update['expression']['value_schema']
            if update['variable_name']=='human_required':
                schema['description'] = (POLICY + '\nFor the qualified intake exception return native false. '
                    'Do not return true solely for the UltraViewer operation or its safely captured session.\n' +
                    scope_old_remote_rules(schema['description']))
            elif update['variable_name'] in {'customer_issue','latest_active_issue'}:
                schema['description'] = ('RPA V015: preserve new receipt-printer installation, USB and confirmed facts '
                    'when the customer supplies a remote session. Do not reduce the active issue to generic remote support.\n' + schema['description'])
        candidate = llm_update('rpa_candidate','boolean',POLICY+'\nReturn native true only for the qualified intake intent; otherwise false. Unknown model/Windows may be clarified at intake.')
        tool['params']['updates'].append(candidate)
        tool['assignments'].append({'dynamic_variable':'rpa_candidate','value_path':'updates.rpa_candidate'})
        changed.append(by_label[label])

    def new_agent(label, text, updates=None, tools=(), y=0, forced=None):
        node = copy.deepcopy(workflow['nodes'][by_label['TECHNICAL']])
        node.update(label=label,position={'x':1800,'y':y},edge_order=[],additional_prompt='',
                    additional_knowledge_base=[],additional_tool_ids=[],entry_behavior='auto',forced_tool_name=forced)
        prompt = node['conversation_config']['agent']['prompt']
        prompt.update(prompt=text,tool_ids=['REPLACE_'+name.upper()+'_TOOL_ID' for name in tools],knowledge_base=[],
                      built_in_tools={'update_state':state_tool(updates,'Apply only this node’s bounded state contract.')} if updates else {})
        nid = 'node_rpa_v015_'+label.lower()
        workflow['nodes'][nid] = node
        by_label[label] = nid
        return nid

    def new_dispatch(label, tool_name, y):
        nid='node_rpa_v015_'+label.lower()
        workflow['nodes'][nid]={'type':'tool','position':{'x':2200,'y':y},'edge_order':[],
            'parent_subgraph_id':None,'tools':[{'tool_id':'REPLACE_'+tool_name.upper()+'_TOOL_ID','schema_overrides':None}],
            'system_tool':None}
        by_label[label]=nid
        return nid

    def edge(source_label,target_label,condition,label,first=False):
        source_id,target_id=by_label[source_label],by_label[target_label]
        eid='edge_rpa_v015_'+source_label.lower()+'_'+label
        workflow['edges'][eid]={'source':source_id,'target':target_id,'forward_condition':condition,'backward_condition':None}
        order=workflow['nodes'][source_id]['edge_order']
        order.insert(0,eid) if first else order.append(eid)
        return eid

    def expression_edge(src,dst,expr,label,first=False):
        return edge(src,dst,{'type':'expression','label':label,'expression':expr},label,first)

    intake_updates=[
        llm_update('rpa_printer_model','string','Exact confirmed KV804, OTHER for a confirmed different model, UNKNOWN if missing. Never guess from USB.'),
        llm_update('rpa_connection_type','string','USB, LAN, OTHER or UNKNOWN from customer evidence; retain explicitly confirmed USB.'),
        llm_update('rpa_platform','string','WINDOWS, MAC, OTHER or UNKNOWN; generic máy tính or assistant assumptions do not prove Windows.'),
        llm_update('rpa_windows_version','string','WINDOWS_11_X64 only when Windows 11 and 64-bit architecture are confirmed by customer/trusted device evidence; OTHER for a confirmed different version; UNKNOWN if missing. Never guess.'),
        llm_update('rpa_app_installed_hint','string','YES, NO or UNKNOWN; record customer answer, not actual installation proof.'),
        llm_update('rpa_app_answered','boolean','True only if the customer answered the Hardware Manager question, including does not know; preserve a confirmed answer.'),
        llm_update('rpa_customer_consent','boolean','True only after explicit consent to automated remote installation/check plus one test page; false if absent/declined/revoked.'),
        llm_update('rpa_intake_decision','string','CONTINUE while eligible or clarifying; UNSUPPORTED for confirmed non-KV804/Mac/non-USB/label/other operation; HUMAN for real-person/callback; DECLINED for refusal/stop before start.'),
        llm_update('rpa_intake_ready','boolean','True only if CONTINUE, KV804, USB, confirmed WINDOWS + WINDOWS_11_X64, app question answered, explicit install/test-print consent. Otherwise false.')]
    new_agent('RPA_PRINTER_INTAKE',INTAKE_PROMPT,intake_updates,y=100)
    new_dispatch('RPA_PREPARE_REMOTE','prepare_printer_rpa',350)
    new_agent('RPA_PREPARE_ROUTER','Silent routing only. Backend prepare response is authoritative. Never change ready/mode/scope/session/key, never call tools, never infer readiness.',y=550)
    new_dispatch('RPA_START_JOB','start_printer_support',750)
    new_agent('RPA_JOB_ROUTER','Silent typed job routing only. Use backend job status/mode/scope/physical flag. Never fabricate completion or call tools.',y=950)
    new_agent('RPA_JOB_MONITOR',MONITOR_PROMPT,[
        llm_update('rpa_handoff_requested','boolean','True only for a fresh real-person/callback request during this RPA job; preserve true once requested. Ordinary stop/cancel is false.'),
        llm_update('rpa_control_failed','boolean','True only after this monitor’s current webhook call FAILED/ERROR. After a successful same-job status read clear to false. Never infer failure from pending status.')],
        tools=TOOL_NAMES[2:],y=1150)
    new_agent('RPA_HUMAN_FALLBACK',
        'Silent fallback. First and only action: local update_state once, then HUMAN_TRIGGER_GATE. '
        'Keep the complete issue; summarize safely that automatic remote execution is unavailable/failed or the customer requests a person. '
        'Never include credentials, claim a transfer succeeded or claim a running/uncertain job was rolled back. '
        'On this node’s local state failure stop without retry or dispatch.',[
        literal_update('rpa_candidate',False),literal_update('human_required',True),
        literal_update('completion_ready',False),literal_update('support_outcome','NONE'),
        literal_update('routing_intent','TECHNICAL'),literal_update('issue_domain','TECHNICAL'),
        llm_update('latest_active_issue','string','Complete concrete printer-installation issue plus sanitized automation fallback reason from current state; no ID/password. Preserve actual model/USB/platform.')],y=1400,forced='update_state')
    new_agent('RPA_SUCCESS_RETURN',
        'Enter ONLY after a typed remote COMPLETED status and physical print verification. '
        'Apply local update_state once, remain silent, then existing SAY_POST_SUPPORT_CHECK asks whether further help is needed. '
        'Do not directly mark RESOLVED_BY_AI or call support_completed.',[
        literal_update('rpa_candidate',False),literal_update('human_required',False),
        literal_update('completion_ready',False),literal_update('support_outcome','NONE')],y=1650,forced='update_state')
    new_agent('RPA_DECLINED_RETURN',
        'Automation declined before start or backend reports ordinary CANCELLED. No new job; no Human solely for declining. '
        'Apply local state once, then return to RETAIL normal guidance. Never claim printer resolved. '
        'Suppress RPA re-entry for this conversation. No direct dispatch/completion.',[
        literal_update('rpa_candidate',False),literal_update('rpa_suppressed',True),
        literal_update('human_required',False),literal_update('completion_ready',False),literal_update('support_outcome','NONE')],y=1850,forced='update_state')

    source_guard=all_of(eq('rpa_pilot_enabled',True),eq('rpa_candidate',True),eq('rpa_suppressed',False),
                       eq('rpa_job_id',''),eq('human_required',False),eq('completion_ready',False),
                       eq('support_outcome','NONE'),eq('business_industry','RETAIL'),eq('issue_domain','TECHNICAL'))
    for label in SOURCES:
        expression_edge(label,'RPA_PRINTER_INTAKE',source_guard,'receipt_usb_intake',first=True)
    expression_edge('RPA_PRINTER_INTAKE','RPA_HUMAN_FALLBACK',any_of(eq('rpa_intake_decision','HUMAN'),eq('rpa_intake_decision','UNSUPPORTED')),'unsupported_or_human')
    expression_edge('RPA_PRINTER_INTAKE','RPA_DECLINED_RETURN',eq('rpa_intake_decision','DECLINED'),'declined')
    expression_edge('RPA_PRINTER_INTAKE','RPA_PREPARE_REMOTE',all_of(eq('rpa_pilot_enabled',True),eq('rpa_intake_decision','CONTINUE'),eq('rpa_intake_ready',True),eq('rpa_customer_consent',True),eq('rpa_printer_model','KV804'),eq('rpa_connection_type','USB'),eq('rpa_platform','WINDOWS'),eq('rpa_windows_version','WINDOWS_11_X64'),eq('rpa_app_answered',True)),'prepare_eligible')
    for src,dst in [('RPA_PREPARE_REMOTE','RPA_PREPARE_ROUTER'),('RPA_START_JOB','RPA_JOB_ROUTER')]:
        edge(src,dst,{'type':'result','successful':True,'label':'tool_success'},'tool_success')
        edge(src,'RPA_HUMAN_FALLBACK',{'type':'result','successful':False,'label':'tool_failure'},'tool_failure')
    expression_edge('RPA_PREPARE_ROUTER','RPA_START_JOB',all_of(eq('rpa_remote_ready',True),eq('rpa_readiness','READY'),eq('rpa_execution_mode','windows_remote'),eq('rpa_execution_scope','ultraviewer_remote')),'trusted_remote_ready')
    edge('RPA_PREPARE_ROUTER','RPA_HUMAN_FALLBACK',{'type':'unconditional','label':'not_ready'},'not_ready')
    complete=all_of(eq('rpa_job_status','COMPLETED'),eq('rpa_physical_print_verified',True),eq('rpa_execution_mode','windows_remote'),eq('rpa_execution_scope','ultraviewer_remote'))
    for src in ['RPA_JOB_ROUTER','RPA_JOB_MONITOR']:
        expression_edge(src,'RPA_HUMAN_FALLBACK',any_of(eq('rpa_job_status','FAILED'),eq('rpa_job_status','NEED_HUMAN')),'failed')
        expression_edge(src,'RPA_HUMAN_FALLBACK',all_of(eq('rpa_job_status','CANCELLED'),eq('rpa_handoff_requested',True)),'cancelled_for_human')
        expression_edge(src,'RPA_DECLINED_RETURN',all_of(eq('rpa_job_status','CANCELLED'),eq('rpa_handoff_requested',False)),'ordinary_cancelled')
        expression_edge(src,'RPA_HUMAN_FALLBACK',all_of(eq('rpa_job_status','COMPLETED'),eq('rpa_handoff_requested',True)),'completed_but_person_requested')
        expression_edge(src,'RPA_SUCCESS_RETURN',all_of(complete,eq('rpa_control_failed',False),eq('rpa_handoff_requested',False)),'paper_confirmed')
    pending=any_of(*(eq('rpa_job_status',s) for s in ['QUEUED','CONNECTING','CHECKING_APP','INSTALLING_APP','CHECKING_PRINTER','INSTALLING_DRIVER','PRINTING','WAITING_CUSTOMER_ACTION','WAITING_PRINT_CONFIRMATION']))
    expression_edge('RPA_JOB_ROUTER','RPA_JOB_MONITOR',all_of(pending,eq('rpa_execution_mode','windows_remote'),eq('rpa_execution_scope','ultraviewer_remote')),'pending')
    edge('RPA_JOB_ROUTER','RPA_HUMAN_FALLBACK',{'type':'unconditional','label':'invalid_result'},'invalid_result')
    for src,dst,var,val in [('RPA_HUMAN_FALLBACK','HUMAN_TRIGGER_GATE','human_required',True),
                            ('RPA_SUCCESS_RETURN','SAY_POST_SUPPORT_CHECK','rpa_candidate',False),
                            ('RPA_DECLINED_RETURN','RETAIL','rpa_suppressed',True)]:
        expression_edge(src,dst,eq(var,val),'state_committed')
    return workflow,changed


def tool_candidates():
    tools,_=build()
    common=prop(description='Trusted support conversation ID from channel middleware.',variable='support_conversation_id')
    properties={'conversation_id':common,
        'printer_type':prop(description='RECEIPT only for this pilot.',choices=['RECEIPT']),
        'printer_model':prop(description='Confirmed KV804 only.',variable='rpa_printer_model'),
        'connection_type':prop(description='Confirmed USB.',variable='rpa_connection_type'),
        'platform':prop(description='Customer-confirmed WINDOWS; backend still checks supported remote profile.',variable='rpa_platform'),
        'windows_version':prop(description='Confirmed WINDOWS_11_X64; UNKNOWN/OTHER cannot start this pilot.',variable='rpa_windows_version'),
        'customer_consent':prop('boolean','Explicit consent to automated install/check and one test page.',variable='rpa_customer_consent'),
        'app_installed_hint':prop(description='Customer answer YES/NO/UNKNOWN; worker probes actual app.',variable='rpa_app_installed_hint')}
    prepare={'tool_config':{'type':'webhook','name':'prepare_printer_rpa','description':'Read-only remote execution preflight; never install or print. Local mode and missing/unvalidated remote executor return UNAVAILABLE.',
        'response_timeout_secs':20,'api_schema':{'url':'https://REPLACE_WITH_YOUR_HTTPS_API/v1/rpa/prepare','method':'POST',
            'path_params_schema':{},'query_params_schema':None,'request_body_schema':{'type':'object','description':'No credentials or executable paths.','properties':properties,'required':list(properties)},
            'request_headers':{'Authorization':{'secret_id':'REPLACE_WITH_AGENT_BEARER_SECRET_ID'},'Content-Type':'application/json'}},
        'assignments':[{'dynamic_variable':dst,'value_path':src} for dst,src in [
            ('rpa_remote_ready','rpa_remote_ready'),('rpa_readiness','rpa_readiness'),('rpa_session_ref','rpa_session_ref'),
            ('rpa_request_key','rpa_request_key'),('rpa_app_installed_hint','rpa_app_installed_hint'),
            ('rpa_reason_code','rpa_reason_code'),('rpa_execution_mode','execution_mode'),('rpa_execution_scope','execution_scope')]],
        'dynamic_variables':{'dynamic_variable_placeholders':{}}}}
    for tool in tools:
        config=tool['tool_config'];api=config['api_schema']
        if config['name']=='start_printer_support':
            props=api['request_body_schema']['properties']
            props['remote_session_ref']['dynamic_variable']='rpa_session_ref'
            props['idempotency_key']['dynamic_variable']='rpa_request_key'
            props['app_installed_hint']['dynamic_variable']='rpa_app_installed_hint'
            props['printer_type']['description']='RECEIPT only. A valid prepare response is required; do not bypass prepare or retry with a new key.'
        if '{job_id}' in api['url']:
            api['path_params_schema']['job_id']['dynamic_variable']='rpa_job_id'
        if config['name']=='resume_printer_support':
            api['request_body_schema']['properties']['action_code']['dynamic_variable']='rpa_customer_action_code'
        config['assignments']=[{'dynamic_variable':dst,'value_path':src} for dst,src in [
            ('rpa_job_id','job_id'),('rpa_job_status','status'),('rpa_execution_mode','execution_mode'),
            ('rpa_execution_scope','execution_scope'),('rpa_physical_print_verified','physical_print_verified'),
            ('rpa_cancel_requested','cancel_requested'),('rpa_customer_action_code','customer_action.code'),
            ('rpa_customer_action_message','customer_action.message'),('rpa_reason_code','reason_code')]]
    return [prepare,*tools]


def defaults():
    return {'rpa_pilot_enabled':False,'support_conversation_id':'',
        'rpa_candidate':False,'rpa_suppressed':False,'rpa_printer_model':'UNKNOWN','rpa_connection_type':'UNKNOWN',
        'rpa_platform':'UNKNOWN','rpa_windows_version':'UNKNOWN','rpa_app_installed_hint':'UNKNOWN','rpa_app_answered':False,
        'rpa_customer_consent':False,'rpa_intake_ready':False,'rpa_intake_decision':'CONTINUE',
        'rpa_remote_ready':False,'rpa_readiness':'UNAVAILABLE','rpa_session_ref':'','rpa_request_key':'',
        'rpa_job_id':'','rpa_job_status':'NONE','rpa_execution_mode':'','rpa_execution_scope':'',
        'rpa_physical_print_verified':False,'rpa_cancel_requested':False,'rpa_handoff_requested':False,
        'rpa_control_failed':False,'rpa_customer_action_code':'','rpa_customer_action_message':'','rpa_reason_code':''}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--input',required=True);parser.add_argument('--output-dir',default=str(DIRECTORY))
    args=parser.parse_args();path=Path(args.input);raw=path.read_bytes();source=json.loads(raw.decode('utf-8-sig'))
    graph,changed=build_workflow(source);directory=Path(args.output_dir);directory.mkdir(parents=True,exist_ok=True)
    stale_order = [{'node_id': key, 'node_label': node.get('label'), 'edge_id': eid,
        'actual_source': source['edges'].get(eid, {}).get('source')}
        for key, node in source['nodes'].items() for eid in node['edge_order']
        if source['edges'].get(eid, {}).get('source') != key]
    files={'workflow.source.json':source,'workflow.rpa-v0.1.15.candidate.json':graph,
        'elevenlabs-rpa-tools.candidate.json':tool_candidates(),'dynamic-variable-defaults.json':defaults(),
        'tool-bindings.example.json':{name:'REPLACE_'+name.upper()+'_TOOL_ID' for name in TOOL_NAMES},
        'change-manifest.json':{'version':'0.1.15','source_file':path.name,'source_sha256':hashlib.sha256(raw).hexdigest(),
            'source_nodes':len(source['nodes']),'source_edges':len(source['edges']),
            'candidate_nodes':len(graph['nodes']),'candidate_edges':len(graph['edges']),
            'changed_existing_nodes':changed,'remote_executor_runtime_validated':False,'elevenlabs_runtime_validated':False,
            'base_prompt_included_in_upload':False,'credentials_persisted_in_uploaded_update_state':False,
            'pilot_enabled_default':False,'preexisting_stale_edge_order_references':stale_order}}
    for name,value in files.items():
        (directory/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    # Preserve uploaded bytes so source_sha256 can be independently verified.
    (directory/'workflow.source.json').write_bytes(raw)
    (directory/'BASE_PROMPT_RPA_EXCEPTION_V015.txt').write_text(POLICY+'\nApply this approved exception to the global base prompt before enabling the pilot. Never set rpa_remote_ready or executor/profile readiness through update_state.\n',encoding='utf-8')
    print(f'Built RPA candidate: {len(graph["nodes"])} nodes / {len(graph["edges"])} edges. No account writes; no remote execution.')


if __name__=='__main__':main()

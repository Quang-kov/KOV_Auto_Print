"""Generate OpenAPI and ElevenLabs API payload candidates; no remote writes."""
import argparse
import copy
import json
from pathlib import Path
from urllib.parse import urlsplit


def prop(kind="string", description="", variable=None, choices=None):
    result = {"type":kind, "description":description}
    if variable:
        result["dynamic_variable"] = variable
    if choices:
        result["description"] += " Allowed values: " + ", ".join(choices) + "."
    return result


def build():
    common = {"conversation_id": prop(description="Trusted conversation identifier supplied by integration middleware.", variable="support_conversation_id")}
    start = {**common, "remote_session_ref":prop(description="Reference returned by secure intake. Never use a password here.", variable="remote_session_ref"),
             "idempotency_key":prop(description="Stable key for this support request; never change on a repeated call.", variable="printer_request_key"),
             "printer_type":prop(description="Type of printer the customer needs help with.", choices=["RECEIPT", "LABEL"]),
             "app_installed_hint":prop(description="Customer's answer; worker independently checks the actual app.", choices=["YES", "NO", "UNKNOWN"])}
    definitions = [
        ("start_printer_support", "POST", "/v1/jobs", start, [], "Start a printer support job only after secure intake, consent and capability gates have passed."),
        ("get_printer_support_status", "GET", "/v1/jobs/{job_id}", None, common, "Read the current job state. Do not interpret QUEUED or a successful HTTP response as hardware success."),
        ("resume_printer_support", "POST", "/v1/jobs/{job_id}/resume", {**common, "action_code":prop(description="Exact customer_action.code returned by the job.", choices=["RECONNECT_USB", "ADMIN_APPROVAL"]), "customer_done":prop("boolean", "True only after the customer explicitly confirms the requested action.")}, [], "Resume the same job after the requested physical action or permission has been completed."),
        ("cancel_printer_support", "POST", "/v1/jobs/{job_id}/cancel", common, [], "Request cancellation. Running critical actions finish at a safe boundary; cancel_requested is not yet cancelled."),
        ("confirm_printer_test", "POST", "/v1/jobs/{job_id}/confirm-print", {**common, "printed_correctly":prop("boolean", "Customer explicitly confirms correct physical output from the intended printer; never infer from a print job disappearing.")}, [], "Record the customer's print result only in WAITING_PRINT_CONFIRMATION. A failed print requires human follow-up."),
    ]
    tools, paths = [], {}
    for name, method, path, properties, query, description in definitions:
        api = {"url":"https://REPLACE_WITH_YOUR_HTTPS_API"+path, "method":method,
               "path_params_schema":({"job_id":prop(description="Opaque job id returned by start tool.", variable="printer_job_id")} if "{job_id}" in path else {}),
               "query_params_schema":({"type":"object", "properties":query, "required":list(query)} if query else None),
               "request_body_schema":({"type":"object", "description":"Validated request. No credential fields allowed.", "properties":properties, "required":list(properties)} if properties else None),
               "request_headers":{"Authorization":{"secret_id":"REPLACE_WITH_AGENT_BEARER_SECRET_ID"}, "Content-Type":"application/json"}}
        tools.append({"tool_config":{"type":"webhook", "name":name, "description":description,
                     "api_schema":api, "response_timeout_secs":20,
                     "assignments":[{"dynamic_variable":"printer_job_id", "value_path":"job_id", "source":"response", "preserve_native_type":True},
                                    {"dynamic_variable":"printer_job_status", "value_path":"status", "source":"response", "preserve_native_type":True}],
                     "dynamic_variables":{"dynamic_variable_placeholders":{}}}})
        operation = {"operationId":name, "summary":description, "security":[{"agent_auth":[]}],
                     "responses":{"200":{"description":"Current job state", "content":{"application/json":{"schema":{"$ref":"#/components/schemas/JobStatus"}}}},
                                  "400":{"description":"Invalid typed input"}, "401":{"description":"Wrong role token"}, "409":{"description":"State or idempotency conflict"}}}
        if "{job_id}" in path:
            operation["parameters"] = [{"name":"job_id", "in":"path", "required":True, "schema":{"type":"string"}}]
        if query:
            operation.setdefault("parameters", []).append({"name":"conversation_id", "in":"query", "required":True, "schema":{"type":"string"}})
        if properties:
            clean = {k:{"type":v["type"], "description":v["description"]} for k,v in properties.items()}
            operation["requestBody"] = {"required":True, "content":{"application/json":{"schema":{"type":"object", "additionalProperties":False, "properties":clean, "required":[k for k in clean if k != "app_installed_hint"]}}}}
        paths.setdefault(path, {})[method.lower()] = operation
    status_props = {name:{"type":"string", "nullable":True} for name in ["job_id", "conversation_id", "execution_mode", "execution_scope", "status", "reason_code", "message", "resolution", "simulation_warning"]}
    status_props.update({name:{"type":"boolean"} for name in ["cancel_requested", "print_attempted", "driver_install_attempted", "customer_confirmed", "physical_print_verified"]})
    status_props["customer_action"] = {"type":"object", "nullable":True, "properties":{"code":{"type":"string"},"message":{"type":"string"}}}
    schemas = {"JobStatus":{"type":"object", "properties":status_props}}
    intake_props = {"conversation_id":{"type":"string"}, "ultraviewer_id":{"type":"string","pattern":"^[0-9]{6,15}$"}, "ultraviewer_password":{"type":"string","writeOnly":True}, "customer_consent":{"type":"boolean"}, "simulation_scenario":{"type":"string"}}
    paths["/v1/sessions"] = {"post":{"operationId":"secure_remote_intake", "summary":"KMS/operator only. NEVER attach this credential endpoint to the LLM.", "security":[{"intake_auth":[]}],
                                       "requestBody":{"required":True,"content":{"application/json":{"schema":{"type":"object","additionalProperties":False,"properties":intake_props,"required":["conversation_id","ultraviewer_id","ultraviewer_password","customer_consent"]}}}},
                                       "responses":{"200":{"description":"Opaque session reference; no password"}}}}
    paths["/v1/worker/claim"] = {"post":{"operationId":"claim_worker_job", "summary":"Worker-only endpoint. May return short-lived connection credentials; never expose to agent.", "security":[{"worker_auth":[]}],
                                         "requestBody":{"required":True,"content":{"application/json":{"schema":{"type":"object","additionalProperties":False,"properties":{"worker_id":{"type":"string"},"profile_sha256":{"type":"string","pattern":"^[a-f0-9]{64}$"},"remote_runtime_ready":{"type":"boolean"}},"required":["worker_id"]}}}}, "responses":{"200":{"description":"One leased job or null"}}}}
    owned = {"worker_id":{"type":"string"},"lease_token":{"type":"string","writeOnly":True}}
    for name, path, role, properties, required in [
        ("worker_heartbeat","/v1/worker/{job_id}/heartbeat","worker_auth",owned,list(owned)),
        ("worker_event","/v1/worker/{job_id}/events","worker_auth",{**owned,"status":{"type":"string"},"reason_code":{"type":"string"},"printer_bound":{"type":"boolean"},"print_attempted":{"type":"boolean"}},[*owned,"status"]),
        ("reset_desktop_worker","/v1/workers/reset","intake_auth",{"worker_id":{"type":"string"},"desktop_checked":{"type":"boolean"}},["worker_id","desktop_checked"])
    ]:
        op = {"operationId":name,"security":[{role:[]}],"requestBody":{"required":True,"content":{"application/json":{"schema":{"type":"object","additionalProperties":False,"properties":properties,"required":required}}}},
              "responses":{"200":{"description":"Broker state or worker acknowledgement"},"401":{"description":"Wrong role token"},"409":{"description":"Invalid state or stale lease"}}}
        if "{job_id}" in path:
            op["parameters"] = [{"name":"job_id","in":"path","required":True,"schema":{"type":"string"}}]
        paths[path] = {"post":op}
    paths["/health"] = {"get":{"operationId":"health","responses":{"200":{"description":"Service version/mode; not proof of hardware readiness"}}}}
    # The same job API has a mode-specific session reference. Local mode accepts
    # only RECEIPT; the operator binds its session to the one registered worker.
    local_start = copy.deepcopy(paths['/v1/jobs']['post']['requestBody']['content']['application/json']['schema'])
    local_start['properties']['local_session_ref'] = local_start['properties'].pop('remote_session_ref')
    local_start['required'] = ['local_session_ref' if k == 'remote_session_ref' else k for k in local_start['required']]
    local_start['properties']['printer_type']['enum'] = ['RECEIPT']
    remote_start = paths['/v1/jobs']['post']['requestBody']['content']['application/json']['schema']
    remote_start['properties']['printer_type']['enum'] = ['RECEIPT', 'LABEL']
    paths['/v1/jobs']['post']['requestBody']['content']['application/json']['schema'] = {'oneOf': [remote_start, local_start]}
    local_intake = {'conversation_id': {'type': 'string'}, 'customer_consent': {'type': 'boolean'},
                    'target_worker_id': {'type': 'string'}}
    paths['/v1/local-sessions'] = {'post': {'operationId': 'secure_local_intake',
        'summary': 'Trusted intake binds customer consent to this worker machine. Not an LLM tool.',
        'security': [{'intake_auth': []}], 'requestBody': {'required': True, 'content': {'application/json': {
        'schema': {'type': 'object', 'additionalProperties': False, 'properties': local_intake,
                   'required': list(local_intake)}}}},
        'responses': {'200': {'description': 'Opaque local session reference and execution_scope=worker_machine'},
                      '409': {'description': 'Wrong mode, worker or missing consent'}}}}
    prepare_props = {name: {'type': 'string'} for name in [
        'conversation_id', 'remote_session_ref', 'printer_type', 'printer_model',
        'connection_type', 'platform', 'windows_version', 'app_installed_hint']}
    prepare_props['customer_consent'] = {'type': 'boolean'}
    prepare_props['printer_type']['enum'] = ['RECEIPT', 'LABEL']
    prepare_props['connection_type']['enum'] = ['USB', 'LAN', 'OTHER', 'UNKNOWN']
    prepare_props['platform']['enum'] = ['WINDOWS', 'MAC', 'OTHER', 'UNKNOWN']
    prepare_props['windows_version']['enum'] = ['WINDOWS_11_X64', 'OTHER', 'UNKNOWN']
    prepare_props['app_installed_hint']['enum'] = ['YES', 'NO', 'UNKNOWN']
    schemas['RemotePreparation'] = {'type': 'object', 'properties': {
        **{name: {'type': 'string', 'nullable': name == 'rpa_reason_code'} for name in [
            'rpa_readiness', 'rpa_session_ref', 'rpa_request_key', 'rpa_app_installed_hint',
            'execution_mode', 'execution_scope', 'rpa_reason_code']},
        'rpa_remote_ready': {'type': 'boolean'}}}
    paths['/v1/rpa/prepare'] = {'post': {
        'operationId': 'prepare_printer_rpa', 'security': [{'agent_auth': []}],
        'summary': 'Preflight only; creates a stable request key. Does not connect, install or print.',
        'requestBody': {'required': True, 'content': {'application/json': {'schema': {
            'type': 'object', 'additionalProperties': False, 'properties': prepare_props,
            'required': [name for name in prepare_props if name not in {'app_installed_hint','remote_session_ref'}]}}}},
        'responses': {'200': {'description': 'READY or UNAVAILABLE; unavailable clears session/key readiness',
            'content': {'application/json': {'schema': {'$ref': '#/components/schemas/RemotePreparation'}}}},
            '400': {'description': 'Invalid typed input'}, '401': {'description': 'Wrong role token'}}}}
    paths['/v1/jobs']['post']['description'] = (
        'In windows_remote mode, /v1/rpa/prepare is mandatory. Use its session reference, '
        'stable request key and app hint. The broker rechecks readiness before enqueue and claim. '
        'Local/simulation contracts are separate; HTTP success is not physical print verification.')
    capture_input = {name: {'type': 'string'} for name in ['conversation_id','ultraviewer_id','ultraviewer_password']}
    capture_input['ultraviewer_id']['pattern'] = '^[0-9]{6,15}$'
    capture_input['ultraviewer_password']['writeOnly'] = True
    capture_input['customer_consent'] = {'type': 'boolean'}
    paths['/v1/remote-access/capture'] = {'post': {
        'operationId': 'capture_remote_access', 'security': [{'capture_auth': []}],
        'summary': 'Scoped transient credential capture only; no remote connection, install or print. One session per conversation, exact replay is idempotent.',
        'requestBody': {'required': True, 'content': {'application/json': {'schema': {
            'type': 'object', 'additionalProperties': False, 'properties': capture_input, 'required': list(capture_input)}}}},
        'responses': {'200': {'description': 'Opaque remote_session_ref, conversation_id, expires_at, status=CAPTURED, rpa_access_captured=true; no credentials'},
            '400': {'description': 'Invalid typed input'}, '401': {'description': 'Wrong or unconfigured capture token'},
            '409': {'description': 'Disabled capture, missing consent, conflicting credentials, consumed/expired session or reused case'}}}}
    openapi = {"openapi":"3.0.3", "info":{"title":"KiotViet Printer Support PoC", "version":"0.1.16"},
               "servers":[{"url":"http://127.0.0.1:8787"}], "paths":paths,
               "components":{"schemas":schemas,"securitySchemes":{name:{"type":"http","scheme":"bearer"} for name in ["agent_auth","intake_auth","worker_auth","capture_auth"]}}}
    return tools, openapi


def local_tools():
    tools, _ = build()
    config = tools[0]['tool_config']
    config['description'] = ('Start a KV804 USB job on the worker machine bound by trusted local intake. '
        'This does not connect to another computer through UltraViewer. Requires explicit customer consent.')
    props = config['api_schema']['request_body_schema']['properties']
    props['local_session_ref'] = prop(description='Reference from trusted /v1/local-sessions intake.', variable='local_session_ref')
    del props['remote_session_ref']
    del props['app_installed_hint']
    props['printer_type'] = prop(description='This local profile supports KV804 receipt printer only.', choices=['RECEIPT'])
    config['api_schema']['request_body_schema']['required'] = list(props)
    return tools


def render_tools(tools, origin, secret_id):
    parsed = urlsplit(origin)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or
            parsed.query or parsed.fragment or parsed.path not in {'', '/'}):
        raise ValueError('Use an HTTPS origin without credentials, path or query')
    if (not isinstance(secret_id, str) or not secret_id or secret_id.startswith('Bearer ')
            or any(c.isspace() for c in secret_id)):
        raise ValueError('ElevenLabs secret ID required; do not supply the bearer token itself')
    rendered = copy.deepcopy(tools)
    for tool in rendered:
        api = tool['tool_config']['api_schema']
        api['url'] = api['url'].replace('https://REPLACE_WITH_YOUR_HTTPS_API', origin.rstrip('/'))
        api['request_headers']['Authorization'] = {'secret_id': secret_id}
    return rendered


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--origin')
    parser.add_argument('--secret-id')
    parser.add_argument('--output', default='runtime/elevenlabs-local-tools.json')
    args = parser.parse_args()
    if args.origin or args.secret_id:
        if not args.origin or not args.secret_id:
            parser.error('--origin and --secret-id are required together')
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(render_tools(local_tools(), args.origin, args.secret_id),
                                     ensure_ascii=False, indent=2), encoding='utf-8')
        print('Rendered local tool candidates:', output, 'No remote writes.')
        return
    directory = Path("config")
    directory.mkdir(exist_ok=True)
    tools, schema = build()
    (directory/"elevenlabs_webhook_tools.candidate.json").write_text(json.dumps(tools, ensure_ascii=False, indent=2), encoding="utf-8")
    (directory/"openapi.json").write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")
    (directory/'elevenlabs_local_tools.candidate.json').write_text(json.dumps(local_tools(), ensure_ascii=False, indent=2), encoding='utf-8')
    print('Generated local/remote tool candidates and OpenAPI. No remote writes.')


if __name__ == "__main__":
    main()

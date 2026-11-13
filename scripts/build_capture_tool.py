"""Render capture_remote_access webhook configuration; no account writes."""
import argparse
import json
from pathlib import Path
from scripts.build_contracts import prop, render_tools

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / 'integration/livechat-rpa-v0.1.16'


def capture_tool():
    properties = {
        'conversation_id': prop(description='Bind to the immutable ElevenLabs conversation ID. Never extract or guess it from customer text.', variable='system__conversation_id'),
        'ultraviewer_id': prop(description='Exact UltraViewer ID explicitly supplied by the customer in this conversation. String of 6-15 ASCII digits; preserve leading zeroes. Remove only visual spaces separating digit groups. Never use the local worker ID or a previous customer ID.'),
        'ultraviewer_password': prop(description='Exact UltraViewer password explicitly supplied by the customer for this session. Preserve case and characters. Never guess, generate, reuse another customer password, or repeat it to the customer.'),
        'customer_consent': prop('boolean', 'Native true only after the customer explicitly requests or permits connection to their computer through the supplied UltraViewer session. This is access consent, not permission to install or print.')}
    return {'tool_config': {
        'type': 'webhook', 'name': 'capture_remote_access',
        'description': ('Create one temporary remote-access session from the credentials the customer explicitly supplied for this chat. '
            'Call only during eligible RETAIL printer RPA intake, with explicit remote-access permission and both exact credential fields. '
            'Do not call for a genuine human/callback request, inferred credentials or missing fields. '
            'This call records access only: it does not connect, install or print. '
            'The result contains only an opaque reference. Never describe capture as a successful connection. '
            'Do not retry on the same turn after a failure or overwrite the captured credentials.'),
        'response_timeout_secs': 20, 'disable_interruptions': True,
        'api_schema': {
            'url': 'https://REPLACE_WITH_YOUR_HTTPS_API/v1/remote-access/capture', 'method': 'POST',
            'path_params_schema': {}, 'query_params_schema': None,
            'request_body_schema': {'type': 'object', 'description': 'Transient credentials supplied by this customer only; backend response never echoes them.',
                'properties': properties, 'required': list(properties)},
            'request_headers': {'Authorization': {'secret_id': 'REPLACE_WITH_CAPTURE_BEARER_SECRET_ID'},
                                'Content-Type': 'application/json'}},
        'assignments': [
            {'dynamic_variable': 'rpa_session_ref', 'value_path': 'remote_session_ref'},
            {'dynamic_variable': 'support_conversation_id', 'value_path': 'conversation_id'},
            {'dynamic_variable': 'rpa_access_captured', 'value_path': 'rpa_access_captured'}],
        'dynamic_variables': {'dynamic_variable_placeholders': {}}}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--origin')
    parser.add_argument('--secret-id', help='ElevenLabs secret ID for capture role only, never the raw token')
    parser.add_argument('--output', default=str(DIRECTORY / 'capture_remote_access.candidate.json'))
    args = parser.parse_args()
    tool = capture_tool()
    if args.origin or args.secret_id:
        if not args.origin or not args.secret_id: parser.error('--origin and --secret-id are required together')
        tool = render_tools([tool], args.origin, args.secret_id)[0]
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(tool, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print('Capture tool configuration:', path, 'No account writes; no connection or job.')


if __name__ == '__main__': main()

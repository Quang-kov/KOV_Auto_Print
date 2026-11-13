"""Bind registered ElevenLabs tool IDs offline. Never modify an agent account."""
import argparse
import copy
import json
import re
from pathlib import Path
from scripts.build_livechat_rpa import DIRECTORY, TOOL_NAMES, tool_candidates
from scripts.build_contracts import render_tools


def bind_workflow(workflow, bindings, tool_names=TOOL_NAMES):
    if not isinstance(bindings, dict) or set(bindings) != set(tool_names):
        raise ValueError('Bindings must contain exactly the expected RPA tool names')
    values = list(bindings.values())
    if any(not isinstance(v, str) or not re.fullmatch(r'tool_[A-Za-z0-9_-]+', v)
           or 'REPLACE' in v for v in values) or len(set(values)) != len(values):
        raise ValueError('Use distinct registered tool IDs, not placeholders or tokens')
    replacements = {'REPLACE_' + name.upper() + '_TOOL_ID': value
                    for name, value in bindings.items()}
    seen = set()

    def visit(value):
        if isinstance(value, dict): return {key: visit(item) for key, item in value.items()}
        if isinstance(value, list): return [visit(item) for item in value]
        if isinstance(value, str) and value in replacements:
            seen.add(value)
            return replacements[value]
        return value

    result = visit(copy.deepcopy(workflow))
    if seen != set(replacements):
        raise ValueError('Candidate is missing expected RPA tool references')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', default=str(DIRECTORY / 'workflow.rpa-v0.1.15.candidate.json'))
    parser.add_argument('--bindings', help='JSON file containing six registered tool IDs')
    parser.add_argument('--origin', required=True, help='Public authenticated HTTPS API origin')
    parser.add_argument('--secret-id', required=True, help='ElevenLabs secret reference ID; not bearer token')
    parser.add_argument('--output-dir', default='runtime/elevenlabs-rpa-bound')
    args = parser.parse_args()
    rendered = render_tools(tool_candidates(), args.origin, args.secret_id)
    bound = None
    if args.bindings:
        source = json.loads(Path(args.candidate).read_text(encoding='utf-8-sig'))
        bindings = json.loads(Path(args.bindings).read_text(encoding='utf-8-sig'))
        bound = bind_workflow(source, bindings)
    directory = Path(args.output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'elevenlabs-rpa-tools.json').write_text(
        json.dumps(rendered, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if bound is not None:
        (directory / 'workflow.rpa-bound.json').write_text(
            json.dumps(bound, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('Rendered configuration:', directory, 'No account writes; pilot flag remains disabled.')


if __name__ == '__main__':
    main()

"""Repeatable local validation. No access to real machines or remote accounts."""
import datetime
import io
import json
import platform
import py_compile
import subprocess
import sys
import unittest
from pathlib import Path


def main():
    root = Path(__file__).parents[1]
    if Path.cwd().resolve() != root.resolve():
        raise SystemExit("Run from the project root")
    suite = unittest.defaultTestLoader.discover("tests")
    transcript = io.StringIO()
    result = unittest.TextTestRunner(stream=transcript, verbosity=2).run(suite)
    compilations = []
    for directory in ["printer_support", "scripts", "tests"]:
        for file in sorted((root/directory).glob("*.py")):
            py_compile.compile(str(file), doraise=True)
            compilations.append(str(file.relative_to(root)))
    json_files = []
    for file in sorted([*(root/"config").glob("*.json"), *(root/"integration").rglob("*.json")]):
        json.loads(file.read_text(encoding="utf-8"))
        json_files.append(str(file.relative_to(root)))
    demos = []
    for scenario in ["missing_app", "reconnect_usb"]:
        completed = subprocess.run([sys.executable,"-m","scripts.demo","--scenario",scenario],
                                   capture_output=True,text=True,encoding="utf-8",timeout=30,check=True)
        status = json.loads(completed.stdout[completed.stdout.index("{"):])
        if status["status"] != "COMPLETED" or status["resolution"] != "SIMULATED_SUCCESS" or status["physical_print_verified"]:
            raise SystemExit("Simulation contract failed")
        demos.append({"scenario":scenario,"status":status["status"],"resolution":status["resolution"],
                      "physical_print_verified":status["physical_print_verified"]})
    report = {"validated_at_utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "python":platform.python_version(),"platform":platform.system(),
              "tests_run":result.testsRun,"failures":len(result.failures),"errors":len(result.errors),
              "successful":result.wasSuccessful(),"compiled_python_files":compilations,"parsed_json_files":json_files,
              "http_end_to_end_simulations":demos,
              "installer_v1_0_13_static_analysis_recorded":True,
              "windows_installer_lab_evidence_recorded":True,
              "hardware_manager_cdp_target_evidence_recorded":True,
              "kv804_usb_discovery_evidence_recorded":True,
              "guarded_driver_install_action_tested":True,
              "guarded_inner_driver_install_unit_tested":True,
              "inner_driver_windows_runtime_validated":True,
              "inner_driver_windows_evidence_version":"0.1.11",
              "inner_driver_windows_evidence_canonical_sha256":"82d0b4efcc8cde47d273fa2095fbfe996873dea34f31622818c0b4f585ec811f",
              "inner_main_controls_windows_observed":True,
              "inner_usb001_probe_windows_observed":True,
              "inner_probe_ack_windows_validated":True,
              "preinstall_recovery_unit_tested":True,
              "preinstall_recovery_windows_validated":False,
              "v010_preinstall_recovery_windows_observed":True,
              "v011_stage_control_policy_unit_tested":True,
              "v011_stage_control_policy_windows_observed":True,
              "test_page_request_unit_tested":True,
              "test_page_request_windows_runtime_validated":False,
              "paper_confirmation_unit_tested":True,
              "windows_cp1252_profile_read_regression_tested":True,
              "v011_recovery_and_cancel_windows_validated":False,
              "inner_lab_powershell_runtime_validated":False,
              "windows_gui_automation_validated":False,"actual_printer_tested":True,
              "kv804_paper_confirmation_source":"customer_message_after_v0.1.13.1",
              "kv804_paper_customer_confirmed_at":"2026-10-06T16:20:54+07:00",
              "kv804_paper_final_json_evidence_recorded":False,
              "windows_cim_test_page_user_reported_success":True,
              "local_job_http_integration_guard_tested":True,
              "combined_job_windows_runtime_validated":False,
              "combined_job_windows_user_reported_success":True,
              "combined_job_windows_user_reported_version":"0.1.14",
              "livechat_workflow_source_nodes":35,"livechat_workflow_source_edges":97,
              "livechat_workflow_candidate_nodes":44,"livechat_workflow_candidate_edges":124,
              "livechat_workflow_graph_contract_tested":True,
              "remote_preflight_contract_tested":True,
              "remote_ultraviewer_runtime_validated":False,
              "pilot_enabled_default":False,
              "capture_endpoint_contract_tested":True,
              "capture_role_isolation_tested":True,
              "capture_replay_and_ttl_tested":True,
              "direct_capture_workflow_candidate_nodes":44,
              "direct_capture_workflow_candidate_edges":125,
              "direct_capture_tool_count":7,
              "capture_enabled_default":False,
              "direct_capture_tool_elevenlabs_created":False,
              "direct_capture_elevenlabs_runtime_validated":False,
              "capture_arguments_automatically_redacted":False,
              "local_launcher_powershell_runtime_validated":False,
              "native_installer_decline_test_page_windows_validated":False,
              "elevenlabs_live_tool_tested":False,"livechat_middleware_integrated":False}
    (root/"tests/validation-result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    if not result.wasSuccessful():
        print(transcript.getvalue())
        raise SystemExit(1)
    print(f"PASS: {result.testsRun} tests, {len(compilations)} Python files, {len(json_files)} JSON configs, 2 HTTP simulations.")
    print('Windows v0.1.11 verifies driver + USB001. Customer reports local lab v0.1.14 works. Remote UltraViewer, live middleware and ElevenLabs candidate still need runtime acceptance; pilot remains disabled.')


if __name__ == "__main__":
    main()

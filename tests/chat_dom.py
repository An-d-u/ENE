"""배포 채팅·Live2D 스크립트를 Node에서 실행하는 공용 테스트 도구."""

import json
from pathlib import Path
import subprocess


def run_dom_case(source, *options):
    completed = subprocess.run(
        ["node", str(Path(__file__).with_name("chat_dom_harness.js")), *options],
        input=source,
        capture_output=True,
        encoding="utf-8",
        timeout=15,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def run_live2d_parameter_case(case_script: str) -> dict:
    web_dir = Path(__file__).resolve().parents[1] / "assets" / "web"
    runtime_paths = [
        str(web_dir / "runtime_live2d_parameter_core.js"),
        str(web_dir / "runtime_live2d_parameter_ui.js"),
        str(web_dir / "runtime_live2d_parameters.js"),
    ]
    node_script = f"""
const fs = require('fs');
const vm = require('vm');

const runtimeSource = {json.dumps(runtime_paths)}.map((path) => fs.readFileSync(path, 'utf8')).join('\\n');
const caseSource = {json.dumps(case_script)};
const context = {{
    window: {{}},
    console: {{
        warn: () => {{}},
    }},
    result: null,
}};

vm.createContext(context);
vm.runInContext(runtimeSource + '\\n' + caseSource, context, {{
    filename: 'runtime_live2d_parameters.js',
}});
process.stdout.write(JSON.stringify(context.result));
"""
    completed = subprocess.run(
        ["node", "-e", node_script],
        check=True,
        timeout=15,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(completed.stdout)

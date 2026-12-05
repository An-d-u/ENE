from pathlib import Path
import json
import re
import subprocess

from tests.test_companion_character_runtime import run_character


WEB_DIR = Path(__file__).resolve().parents[1] / "assets" / "web"
SCRIPT_PATH = WEB_DIR / "script.js"


def _script_text() -> str:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8-sig")
    script_paths = re.findall(r'<script src="([^"]+\.js)"></script>', html)
    runtime_paths = [
        path for path in script_paths
        if not path.startswith("lib/") and not path.startswith("qrc:")
    ]
    if runtime_paths:
        return "\n".join((WEB_DIR / path).read_text(encoding="utf-8-sig") for path in runtime_paths)
    return SCRIPT_PATH.read_text(encoding="utf-8-sig")


def _runtime_motion_state_text() -> str:
    return (WEB_DIR / "runtime_motion_state.js").read_text(encoding="utf-8-sig")


def _gesture_runtime_text() -> str:
    return (WEB_DIR / "runtime_gesture_engine.js").read_text(encoding="utf-8-sig")


def _live2d_parameter_runtime_text() -> str:
    return "\n".join(
        (WEB_DIR / path).read_text(encoding="utf-8-sig")
        for path in [
            "runtime_live2d_parameter_core.js",
            "runtime_live2d_parameter_ui.js",
            "runtime_live2d_parameters.js",
        ]
    )


def _run_live2d_parameter_runtime_case(case_script: str) -> dict:
    runtime_paths = [
        str(WEB_DIR / "runtime_live2d_parameter_core.js"),
        str(WEB_DIR / "runtime_live2d_parameter_ui.js"),
        str(WEB_DIR / "runtime_live2d_parameters.js"),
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
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(completed.stdout)


def _run_image_avatar_runtime_case(case_script: str) -> dict:
    runtime_path = str(WEB_DIR / "runtime_image_avatar.js")
    node_script = f"""
const fs = require('fs');
const vm = require('vm');

const runtimeSource = fs.readFileSync({json.dumps(runtime_path)}, 'utf8');
const caseSource = {json.dumps(case_script)};
const stageChildren = [];
function makePoint() {{
    return {{
        x: 0,
        y: 0,
        set(x, y) {{
            this.x = x;
            this.y = y === undefined ? x : y;
        }},
    }};
}}
const context = {{
    window: {{
        innerWidth: 1000,
        innerHeight: 800,
        eneModelConfig: {{}},
    }},
    PIXI: {{
        Sprite: class {{
            constructor(texture) {{
                this.texture = texture;
                this.anchor = makePoint();
                this.scale = makePoint();
                this.destroyed = false;
            }}
            destroy() {{
                this.destroyed = true;
            }}
        }},
        Texture: {{
            from: (path) => ({{ path }}),
        }},
        Text: class {{
            constructor(text) {{
                this.text = text;
                this.anchor = makePoint();
            }}
            destroy() {{}}
        }},
    }},
    app: {{
        stage: {{
            children: stageChildren,
            addChild(child) {{
                stageChildren.push(child);
            }},
            removeChild(child) {{
                const index = stageChildren.indexOf(child);
                if (index >= 0) {{
                    stageChildren.splice(index, 1);
                }}
            }},
        }},
    }},
    console: {{
        warn: () => {{}},
        log: () => {{}},
    }},
    result: null,
}};
context.window.PIXI = context.PIXI;
context.window.app = context.app;

vm.createContext(context);
vm.runInContext(runtimeSource + '\\n' + caseSource, context, {{
    filename: 'runtime_image_avatar.js',
}});
process.stdout.write(JSON.stringify(context.result));
"""
    completed = subprocess.run(
        ["node", "-e", node_script],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(completed.stdout)


def _run_head_pat_runtime_case(case_script: str) -> dict:
    runtime_paths = [
        str(WEB_DIR / "runtime_character_state.js"),
        str(WEB_DIR / "runtime_motion_state.js"),
        str(WEB_DIR / "runtime_head_pat.js"),
    ]
    node_script = f"""
const fs = require('fs');
const vm = require('vm');

const runtimeSource = {json.dumps(runtime_paths)}.map((path) => fs.readFileSync(path, 'utf8')).join('\\n');
const preludeSource = 'function isImageAvatarMode() {{ return Boolean(window.imageMode); }}';
const caseSource = {json.dumps(case_script)};
const changeCalls = [];
const timeoutCallbacks = [];
let headPatCount = 0;
const context = {{
    window: {{
        live2dModel: null,
        crypto: {{ randomUUID:()=> '00000000-0000-4000-8000-000000000001' }},
        pyBridge: {{
            increment_head_pat_count_from_js() {{
                headPatCount += 1;
            }},
        }},
    }},
    document: {{
        getElementById(id) {{
            if (id === 'chat-container') {{
                return {{
                    contains() {{
                        return false;
                    }},
                }};
            }}
            return null;
        }},
    }},
    performance: {{
        now() {{
            return 1000;
        }},
    }},
    setTimeout(callback) {{
        timeoutCallbacks.push(callback);
        return timeoutCallbacks.length;
    }},
    clearTimeout() {{}},
    changeExpression(emotion, options) {{
        changeCalls.push({{ emotion, options: options || {{}} }});
    }},
    console: {{
        warn: () => {{}},
        log: () => {{}},
    }},
    imageAvatarState: {{
        sprite: null,
    }},
    changeCalls,
    timeoutCallbacks,
    getHeadPatCount() {{
        return headPatCount;
    }},
    result: null,
}};
context.window.imageAvatarState = context.imageAvatarState;

vm.createContext(context);
vm.runInContext(preludeSource + '\\n' + runtimeSource + '\\n' +
    "characterDisposed=false; characterHost={{kind:'pc',currentModel:()=> 'synthetic',emitInput(){{}}}};\\n" +
    caseSource + '\\nresult = {{ ...result, changeCalls, headPatCount: getHeadPatCount(), timeoutCount: timeoutCallbacks.length }};', context, {{
    filename: 'runtime_head_pat.js',
}});
process.stdout.write(JSON.stringify(context.result));
"""
    completed = subprocess.run(
        ["node", "-e", node_script],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(completed.stdout)


def _run_motion_state_runtime_case(case_script: str) -> dict:
    runtime_path = str(WEB_DIR / "runtime_motion_state.js")
    node_script = f"""
const fs = require('fs');
const vm = require('vm');

const runtimeSource = fs.readFileSync({json.dumps(runtime_path)}, 'utf8');
const caseSource = {json.dumps(case_script)};
const context = {{
    window: {{
        innerWidth: 1000,
        innerHeight: 800,
        eneModelConfig: {{}},
        live2dModel: null,
    }},
    performance: {{
        now() {{
            return 1000;
        }},
    }},
    console: {{
        warn: () => {{}},
        log: () => {{}},
    }},
    result: null,
}};

vm.createContext(context);
vm.runInContext(runtimeSource + '\\n' + caseSource, context, {{
    filename: 'runtime_motion_state.js',
}});
process.stdout.write(JSON.stringify(context.result));
"""
    completed = subprocess.run(
        ["node", "-e", node_script],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(completed.stdout)


def test_tracking_runtime_supports_body_y_and_z_parameter_map():
    script = _runtime_motion_state_text()

    assert "bodyAngleY: resolveParam('bodyAngleY', 'ParamBodyAngleY')" in script
    assert "bodyAngleZ: resolveParam('bodyAngleZ', 'ParamBodyAngleZ')" in script
    assert "if (support.bodyAngleY) coreModel.setParameterValueById(support.bodyAngleY, idleBodyY + gestureBodyY);" in script
    assert "if (support.bodyAngleZ) coreModel.setParameterValueById(support.bodyAngleZ, idleBodyZ + gestureBodyZ);" in script


def test_tracking_runtime_supports_synthetic_gesture_offsets():
    script = _runtime_motion_state_text()

    assert "window.setSyntheticGestureOffsets = function (offsets = {})" in script
    assert "angleZ: resolveParam('angleZ', 'ParamAngleZ')" in script
    assert "function resolveSyntheticGestureOffsetsForHeadPat()" in script
    assert "const gestureOffsets = resolveSyntheticGestureOffsetsForHeadPat();" in script
    assert "const idleAngleZ = idleOffsets && Number.isFinite(idleOffsets.angleZ) ? idleOffsets.angleZ : 0;" in script
    assert "if (support.angleZ) coreModel.setParameterValueById(support.angleZ, idleAngleZ + gestureAngleZ);" in script
    assert "function buildCompensatedTrackingEyeTarget" in script
    assert "if (support.eyeBallX) coreModel.setParameterValueById(support.eyeBallX, eyeTarget.eyeX);" in script


def test_tracking_runtime_blends_center_gaze_with_motion_eye_offsets():
    result = _run_motion_state_runtime_case(
        """
const calls = {};
const coreModel = {
    getParameterIndex(id) {
        return [
            'ParamAngleX',
            'ParamAngleY',
            'ParamAngleZ',
            'ParamBodyAngleX',
            'ParamBodyAngleY',
            'ParamBodyAngleZ',
            'ParamEyeBallX',
            'ParamEyeBallY',
            'ParamBreath',
        ].includes(id) ? 0 : -1;
    },
    setParameterValueById(id, value) {
        calls[id] = value;
    },
};

window.setSyntheticGestureOffsets({ eyeX: -0.05, eyeY: 0.02 });
applyTrackingParams(
    coreModel,
    0,
    0,
    { angleX: 6, angleY: 4, angleZ: 2, eyeX: 0.10, eyeY: 0.04 },
    { x: 0.40, y: -0.20, weight: 1 }
);

result = {
    eyeX: calls.ParamEyeBallX,
    eyeY: calls.ParamEyeBallY,
    oldEyeX: -0.05,
    oldEyeY: 0.04 + 0.02,
};
"""
    )

    assert result["eyeX"] > result["oldEyeX"]
    assert result["eyeY"] > result["oldEyeY"]
    assert round(result["eyeX"], 3) == 0.265
    assert round(result["eyeY"], 3) == 0.256


def test_tracking_runtime_calculates_screen_center_gaze_from_face_anchor():
    result = _run_motion_state_runtime_case(
        """
window.live2dModel = {
    x: 0,
    y: 0,
    getBounds() {
        return { x: 260, y: 100, width: 200, height: 300 };
    },
};

result = calculateScreenCenterGazeInput(window.live2dModel);
"""
    )

    assert round(result["x"], 3) == 0.28
    assert round(result["y"], 3) == 0.41
    assert result["weight"] == 1


def test_tracking_runtime_keeps_center_gaze_visible_when_mouse_target_is_small():
    result = _run_motion_state_runtime_case(
        """
result = {
    disabled: resolveScreenCenterGazeWeight(0.4, 0.4, false),
    tiny: resolveScreenCenterGazeWeight(0.04, -0.03, true),
    small: resolveScreenCenterGazeWeight(0.16, 0.05, true),
    large: resolveScreenCenterGazeWeight(0.9, -0.4, true),
};
"""
    )

    assert result["disabled"] == 1
    assert result["tiny"] == 1
    assert result["small"] > 0.9
    assert 0.24 <= result["large"] <= 0.32


def test_tracking_runtime_counter_gaze_responds_to_head_and_body_pose_without_root_shift():
    result = _run_motion_state_runtime_case(
        """
const headLeft = buildCompensatedTrackingEyeTarget(
    0,
    0,
    { angleX: -10, angleZ: -8, bodyX: -5, bodyZ: -3, eyeX: 0, eyeY: 0 },
    {},
    { x: 0, y: 0, weight: 1 }
);
const headRight = buildCompensatedTrackingEyeTarget(
    0,
    0,
    { angleX: 10, angleZ: 8, bodyX: 5, bodyZ: 3, eyeX: 0, eyeY: 0 },
    {},
    { x: 0, y: 0, weight: 1 }
);
result = { headLeft, headRight };
"""
    )

    assert result["headLeft"]["eyeX"] > 0.18
    assert result["headRight"]["eyeX"] < -0.18
    assert round(result["headLeft"]["eyeX"], 3) == -round(result["headRight"]["eyeX"], 3)


# 쓰다듬기와 다른 모션 레이어가 같은 Live2D 파라미터를 공유할 때의 회귀 테스트.
def test_tracking_runtime_suppresses_synthetic_gestures_during_head_pat_motion():
    result = _run_motion_state_runtime_case(
        """
const calls = {};
const coreModel = {
    getParameterIndex(id) {
        return [
            'ParamAngleX',
            'ParamAngleY',
            'ParamAngleZ',
            'ParamBodyAngleX',
            'ParamBodyAngleY',
            'ParamBodyAngleZ',
            'ParamEyeBallX',
            'ParamEyeBallY',
            'ParamBreath',
        ].includes(id) ? 0 : -1;
    },
    setParameterValueById(id, value) {
        calls[id] = value;
    },
};

window.setSyntheticGestureOffsets({
    angleX: 9,
    angleY: 7,
    angleZ: 5,
    bodyX: 4,
    bodyY: 3,
    bodyZ: 2,
    eyeX: 0.25,
    eyeY: -0.20,
    breath: 0.8,
});
headPatGestureSuppression = 1;
applyTrackingParams(coreModel, 0, 0, { angleX: 1, angleY: -2, bodyX: 0.5, bodyY: 0.25, bodyZ: -0.5, eyeX: 0, eyeY: 0, breath: 0.1 });
applyIdleBreathParam(coreModel, { breath: 0.1 });
result = calls;
"""
    )

    assert result["ParamAngleX"] == 1
    assert result["ParamAngleY"] == -2
    assert result["ParamAngleZ"] == 0
    assert result["ParamBodyAngleX"] == 0.5
    assert result["ParamBodyAngleY"] == 0.25
    assert result["ParamBodyAngleZ"] == -0.5
    assert result["ParamBreath"] == 0.1


def test_tracking_runtime_applies_idle_angle_z_during_head_pat_motion():
    result = _run_motion_state_runtime_case(
        """
const calls = {};
const coreModel = {
    getParameterIndex(id) {
        return ['ParamAngleZ', 'ParamBodyAngleZ'].includes(id) ? 0 : -1;
    },
    setParameterValueById(id, value) {
        calls[id] = value;
    },
};

window.setSyntheticGestureOffsets({ angleZ: 0, bodyZ: 0 });
headPatGestureSuppression = 1;
applyTrackingParams(coreModel, 0, 0, { angleZ: -6, bodyZ: 3 });
result = calls;
"""
    )

    assert result["ParamAngleZ"] == -6
    assert result["ParamBodyAngleZ"] == 3


def test_tracking_runtime_cross_fades_gesture_offsets_when_head_pat_starts():
    result = _run_motion_state_runtime_case(
        """
window.setSyntheticGestureOffsets({
    angleZ: 10,
    bodyX: 8,
    bodyZ: -6,
    breath: 0.6,
});
captureHeadPatGestureCarryover();
window.setSyntheticGestureOffsets({
    angleZ: 0,
    bodyX: 0,
    bodyZ: 0,
    breath: 0,
});
headPatGestureSuppression = 0.35;
headPatGestureCarryBlend = 0.5;
const blended = resolveSyntheticGestureOffsetsForHeadPat();
result = blended;
"""
    )

    assert result["angleZ"] > 0
    assert result["bodyX"] > 0
    assert result["bodyZ"] < 0
    assert result["breath"] > 0
    assert result["angleZ"] < 10
    assert result["bodyX"] < 8


def test_tracking_runtime_preserves_captured_tilt_when_live_gesture_clears_for_head_pat():
    result = _run_motion_state_runtime_case(
        """
window.setSyntheticGestureOffsets({
    angleX: -7,
    angleY: 4,
    angleZ: -15,
    bodyX: -0.8,
    eyeX: 0.12,
});
captureHeadPatGestureCarryover();
window.clearSyntheticGestureOffsets();
headPatGestureSuppression = 0.35;
headPatGestureCarryBlend = 1;
const firstFrame = resolveSyntheticGestureOffsetsForHeadPat();
headPatGestureCarryBlend = 0.5;
const midFade = resolveSyntheticGestureOffsetsForHeadPat();
result = { firstFrame, midFade };
"""
    )

    assert result["firstFrame"]["angleZ"] == -15
    assert result["firstFrame"]["angleX"] == -7
    assert result["firstFrame"]["bodyX"] == -0.8
    assert result["midFade"]["angleZ"] == -7.5
    assert result["midFade"]["angleX"] == -3.5
    assert result["midFade"]["bodyX"] == -0.4


def test_expressive_accent_motion_continues_when_head_pat_starts():
    result = _run_motion_state_runtime_case(
        """
window.isHeadPatEffectActive = function () { return true; };
window.isSyntheticGestureActive = function () { return false; };
expressiveMotionEnabled = true;
expressiveAccentMotionState = {
    activeName: 'test-accent',
    lastName: '',
    startedAt: 1000,
    durationMs: 1000,
    motion: {
        frames: [
            { t: 0.00, value: {} },
            { t: 0.50, value: { bodyY: 6, rootYPercent: -0.5, breath: 0.8 } },
            { t: 1.00, value: {} },
        ],
    },
    nextCheckAt: 0,
};
const offsets = buildExpressiveAccentMotionOffsets(1500, false);
result = {
    offsets,
    activeName: expressiveAccentMotionState.activeName,
};
"""
    )

    assert result["offsets"]["bodyY"] == 6
    assert result["offsets"]["rootYPercent"] == -0.5
    assert result["activeName"] == "test-accent"


def test_expressive_pose_transition_defaults_fades_and_preserves_toggle_state():
    result = _run_motion_state_runtime_case(
        """
const initial = {
    enabled: expressivePoseTransitionsEnabled,
    blend: expressivePoseTransitionBlend,
};
window.setExpressiveMotionConfig(true, 1, 1, 1, true);
const enabledAfterSixTenths = updateExpressivePoseTransitionBlend(0.6);
const beforeReverse = expressivePoseTransitionBlend;
window.setExpressiveMotionConfig(true, 1, 1, 1, false);
const afterReverse = updateExpressivePoseTransitionBlend(0.1);
window.setExpressiveMotionConfig(true, 1, 1, 1, true);
updateExpressivePoseTransitionBlend(0.1);
window.setExpressiveMotionConfig(false, 1, 1, 1, true);
const disabledGlobally = {
    enabled: expressivePoseTransitionsEnabled,
    blend: expressivePoseTransitionBlend,
};
window.setExpressiveMotionConfig(true, 1, 1, 1, true);
const afterGlobalReenable = updateExpressivePoseTransitionBlend(0.1);
result = {
    initial,
    enabledAfterSixTenths,
    beforeReverse,
    afterReverse,
    disabledGlobally,
    afterGlobalReenable,
};
"""
    )

    assert result["initial"] == {"enabled": False, "blend": 0}
    assert abs(result["enabledAfterSixTenths"] - 0.9502) < 0.001
    assert 0 < result["afterReverse"] < result["beforeReverse"]
    assert result["disabledGlobally"] == {"enabled": True, "blend": 0}
    assert 0 < result["afterGlobalReenable"] < 1


def test_expressive_pose_transition_scales_only_pose_layer():
    result = _run_motion_state_runtime_case(
        """
expressivePoseTransitionBlend = 1;
result = composeExpressiveMotionLayers(
    { angleX: 4, bodyY: 2 },
    { angleX: 3, angleY: 5 },
    { bodyX: 7 },
    { bodyZ: 11 },
    { breath: 13 },
    { eyeX: 0.17 }
);
"""
    )

    assert result["angleX"] == 5
    assert result["bodyY"] == 1
    assert result["angleY"] == 5
    assert result["bodyX"] == 7
    assert result["bodyZ"] == 11
    assert result["breath"] == 13
    assert result["eyeX"] == 0.17


def test_expressive_pose_transition_does_not_change_non_pose_runtime_channels():
    result = _run_motion_state_runtime_case(
        """
function runPoseToggleCase(enabled) {
    window.setExpressiveMotionConfig(true, 1, 1, 0, enabled);
    expressivePoseTransitionBlend = enabled ? 1 : 0;
    expressiveMotionCurrentPose = normalizeSyntheticGestureOffsets({ angleX: 4 });
    expressiveMotionFromPose = normalizeSyntheticGestureOffsets({ angleX: 4 });
    expressiveMotionTargetPose = normalizeSyntheticGestureOffsets({ angleX: 4 });
    expressiveMotionTransitionStartedAt = 0;
    expressiveMotionTransitionDurationMs = 1;
    expressiveMotionHoldUntilMs = 999999;
    expressiveMotionPhase = 0;
    expressiveMotionLaggedOffsets = createEmptySyntheticGestureOffsets();
    expressiveTorsoMotionLaggedOffsets = createEmptySyntheticGestureOffsets();
    expressiveSpeechEnergyRaw = 0;
    expressiveSpeechEnergySmoothed = 0;
    expressiveSpeechMotionEnergyFiltered = 0;
    expressiveSpeechActivityBlend = 0;
    expressiveSpeechEnergyUpdatedAt = -100000;
    lastSpeechAt = -100000;
    expressiveAccentMotionState = createExpressiveAccentMotionState();
    expressiveAccentMotionState.nextCheckAt = 999999;
    expressiveMicroGazeState = createExpressiveMicroGazeState();
    expressiveMicroGazeState.nextCheckAt = 999999;
    let randomCalls = 0;
    Math.random = function () {
        randomCalls += 1;
        return 0.5;
    };
    return {
        offsets: buildExpressiveStyleMotionOffsets(1000, 16),
        randomCalls,
    };
}
const disabled = runPoseToggleCase(false);
const enabled = runPoseToggleCase(true);
const unchangedKeys = Object.keys(disabled.offsets).filter((key) => key !== 'angleX');
result = {
    disabled,
    enabled,
    unchanged: unchangedKeys.every((key) => disabled.offsets[key] === enabled.offsets[key]),
};
"""
    )

    assert result["disabled"]["randomCalls"] == result["enabled"]["randomCalls"]
    assert result["unchanged"] is True
    assert result["disabled"]["offsets"]["angleX"] != result["enabled"]["offsets"]["angleX"]


def test_expressive_pose_transition_uses_idle_only_low_weights():
    result = _run_motion_state_runtime_case(
        """
const addedNames = ['drift-left-counter', 'drift-right-counter', 'shy-side-hold'];
const idleCandidates = EXPRESSIVE_MOTION_POSES.filter((pose) => EXPRESSIVE_IDLE_POSE_NAMES.has(pose.name));
const addedWeight = idleCandidates
    .filter((pose) => addedNames.includes(pose.name))
    .reduce((total, pose) => total + getExpressiveMotionPoseWeight(pose, false), 0);
const totalWeight = idleCandidates.reduce(
    (total, pose) => total + getExpressiveMotionPoseWeight(pose, false),
    0
);
result = {
    idleWeights: Object.fromEntries(addedNames.map((name) => {
        const pose = EXPRESSIVE_MOTION_POSES.find((candidate) => candidate.name === name);
        return [name, getExpressiveMotionPoseWeight(pose, false)];
    })),
    addedRatio: addedWeight / totalWeight,
    speechIncludesAddedPose: addedNames.some((name) => EXPRESSIVE_SPEECH_POSE_NAMES.has(name)),
};
"""
    )

    assert result["idleWeights"] == {
        "drift-left-counter": 0.18,
        "drift-right-counter": 0.18,
        "shy-side-hold": 0.12,
    }
    assert abs(result["addedRatio"] - 0.14) < 0.005
    assert result["speechIncludesAddedPose"] is False


def test_curious_look_leans_head_and_body_left_opposite_question_tilt():
    result = _run_motion_state_runtime_case(
        """
const motion = EXPRESSIVE_ACCENT_MOTIONS.find((candidate) => candidate.name === 'curious-look');
const peak = motion.frames.find((frame) => frame.value && frame.value.bodyX);
result = {
    angleX: peak.value.angleX,
    angleZ: peak.value.angleZ,
    bodyX: peak.value.bodyX,
    bodyZ: peak.value.bodyZ,
};
"""
    )

    assert result["angleX"] < 0
    assert result["angleZ"] < 0
    assert result["bodyX"] < 0
    assert result["bodyZ"] < 0


def test_disabled_bounce_grooves_never_enter_automatic_pool():
    result = _run_motion_state_runtime_case(
        """
const disabledNames = ['bounce-groove-small', 'bounce-groove-large'];
const disabledMotions = EXPRESSIVE_ACCENT_MOTIONS.filter((motion) => disabledNames.includes(motion.name));
expressiveAccentMotionState.lastName = '';
Math.random = () => 0.999999;
const selectedIdle = pickWeightedExpressiveAccentMotion(false);
const selectedSpeech = pickWeightedExpressiveAccentMotion(true);
result = {
    flags: Object.fromEntries(disabledMotions.map((motion) => [motion.name, motion.enabled])),
    selectedIdle: selectedIdle && selectedIdle.name,
    selectedSpeech: selectedSpeech && selectedSpeech.name,
};
"""
    )

    assert result["flags"] == {
        "bounce-groove-small": False,
        "bounce-groove-large": False,
    }
    assert result["selectedIdle"] not in result["flags"]
    assert result["selectedSpeech"] not in result["flags"]


def test_expressive_motion_moves_idle_and_speaking_model_and_yields_to_head_pat():
    case = r"""
context.Math = Object.create(Math);
context.Math.random = () => 0.5;
const character = context.createCharacter({...host, kind: 'pc'}, canvas);
await character.applySnapshot({...snapshot, settings: {
    ...snapshot.settings, enable_idle_motion: false, enable_expressive_motion: false,
    enable_auto_eye_blink: false,
}});
async function poseAfter(count, speaking = false) {
    for (let i = 0; i < count; i++) {
        if (speaking) context.applyMouthPose({source: 'rms', open: 1});
        await tick();
    }
    return {bodyY: values.get('ParamBodyAngleY'), breath: values.get('ParamBreath'),
        y: context.live2dModel.y};
}
const rest = await poseAfter(1);
context.setExpressiveMotionConfig(true, 1, 1, 2);
const idle = await poseAfter(12);
const speaking = await poseAfter(14, true);
assert.notEqual(idle.bodyY, rest.bodyY);
assert.notEqual(idle.y, rest.y);
assert.ok(speaking.bodyY > idle.bodyY + 0.5);
assert.ok(speaking.breath > idle.breath + 0.4);

const pat = {source: 'phone', model_version: snapshot.model_version, interaction_id: 'synthetic',
    interaction_no: 1, seq: 0, phase: 'accepted', intensity: 0.8};
assert.equal(context.playSyntheticGesture('nod'), true);
assert.equal(character.applyHeadPat(pat), true);
await poseAfter(8);
assert.equal(values.get('ParamEyeLOpen'), 0);
assert.equal(values.get('ParamEyeROpen'), 0);
assert.equal(context.isSyntheticGestureActive(), false);
assert.equal(context.playSyntheticGesture('nod'), false);
assert.equal(character.applyHeadPat({...pat, seq: 1, phase: 'ended'}), true);
await poseAfter(20);
assert.equal(context.playSyntheticGesture('nod'), true);
context.stopSyntheticGesture();
context.setExpressiveMotionConfig(false);
assert.deepEqual(await poseAfter(20), rest);

// Cubism이 매 프레임 기본 눈 모양 위에 그리는 표정과 모델 좌표를 기록한다.
const core = context.live2dModel.internalModel.coreModel;
const neutralEyes = {ParamEyeLOpen: 1, ParamEyeROpen: 1, ParamEyeLSquint: 0, ParamEyeRSquint: 0};
core.multiplyParameterValueById = (id, factor, weight = 1) =>
    values.set(id, values.get(id) * (1 + (factor - 1) * weight));
core.addParameterValueById = (id, offset, weight = 1) =>
    values.set(id, values.get(id) + offset * weight);
const eyeIds = [...Object.keys(neutralEyes), 'ParamEyeBallX', 'ParamEyeBallY'];
const eyeFrames = [];
context.Math.random = () => gazeRoll;
context.setExpressiveMotionConfig(true);
for (let i = 0; i < 140; i++) {
    for (const [id, value] of Object.entries(neutralEyes)) core.setParameterValueById(id, value);
    await tick();
    eyeFrames.push(Object.fromEntries(eyeIds.map(id => [id, values.get(id)])));
}
character.dispose();
return eyeFrames;
"""
    # 같은 시각의 기본 몸동작에서 미세 시선이 추가한 차이만 비교한다.
    glance, quiet = [run_character(f"const gazeRoll = {roll};\n" + case) for roll in (0.2, 0.99)]
    peak = max(range(len(glance)), key=lambda i: glance[i]["ParamEyeLSquint"])
    for eye in ("L", "R"):
        opened, smiled = f"ParamEye{eye}Open", f"ParamEye{eye}Squint"
        assert 0 < glance[peak][opened] < quiet[peak][opened] <= 1
        assert glance[peak][smiled] > quiet[peak][smiled] == 0
    for axis in ("ParamEyeBallX", "ParamEyeBallY"):
        assert abs(glance[peak][axis] - quiet[peak][axis]) > 0.001
    assert any(
        active["ParamEyeLOpen"] == active["ParamEyeROpen"] == 1
        and active["ParamEyeLSquint"] == active["ParamEyeRSquint"] == 0
        and all(abs(active[axis] - idle[axis]) < 0.001 for axis in ("ParamEyeBallX", "ParamEyeBallY"))
        for active, idle in zip(glance[peak + 1:], quiet[peak + 1:], strict=True)
    )


def test_gesture_player_animates_and_clears_the_model_after_finish_or_cancel():
    run_character(r"""
const character = context.createCharacter({...host, kind: 'pc'}, canvas);
await character.applySnapshot({...snapshot, settings: {
    ...snapshot.settings, enable_idle_motion: false, enable_expressive_motion: false,
}});
async function advance(count) {
    for (let i = 0; i < count; i++) await tick();
}
assert.equal(context.playSyntheticGesture('unknown'), false);
assert.equal(context.isSyntheticGestureActive(), false);
for (const gesture of ['bow', 'shake', 'surprise', 'sway']) {
    assert.equal(context.playSyntheticGesture(gesture), true);
    context.stopSyntheticGesture();
}
assert.equal(context.playSyntheticGesture('nod'), true);
await advance(5);
assert.ok(values.get('ParamAngleY') < 0);
await advance(6);
assert.ok(values.get('ParamAngleY') > 0);
await advance(41);
assert.equal(context.isSyntheticGestureActive(), false);
assert.equal(values.get('ParamAngleY'), 0);

assert.equal(context.playSyntheticGesture('tilt'), true);
await advance(7);
assert.ok(values.get('ParamAngleZ') < 0);
context.stopSyntheticGesture();
await advance(2);
assert.equal(context.isSyntheticGestureActive(), false);
assert.equal(values.get('ParamAngleZ'), 0);
await advance(6);
assert.equal(values.get('ParamAngleZ'), 0);
character.dispose();
""")


def test_idle_synthetic_gestures_are_visible_but_settle_stays_subtle():
    script = _gesture_runtime_text()

    assert '{ t: 0.28, value: { angleX: -8, eyeX: -0.28 } }' in script
    assert '{ t: 0.58, value: { angleX: 8, eyeX: 0.28 } }' in script
    assert '{ t: 0.36, value: { angleY: -7, eyeY: -0.12 } }' in script
    assert '{ t: 0.68, value: { angleY: 5, eyeY: 0.08 } }' in script
    assert '{ t: 0.38, value: { angleX: -6, angleZ: -11, eyeX: 0.12 } }' in script
    assert '{ t: 0.72, value: { angleX: -5, angleZ: -9, eyeX: 0.08 } }' in script
    assert '{ t: 0.35, value: { bodyY: -0.8, breath: 0.2 } }' in script
    assert '{ t: 0.70, value: { bodyY: 0.4, breath: 0.1 } }' in script


def test_bridge_connects_gesture_signal_to_runtime_player():
    script = (WEB_DIR / "runtime_bridge.js").read_text(encoding="utf-8-sig")

    assert "window.pyBridge.gesture_requested.connect(function (gesture)" in script
    assert "window.scheduleSyntheticGestureDuringSpeech(gesture);" in script
    assert "window.playSyntheticGesture(gesture);" in script
    assert "window.notifySyntheticGestureSpeechActivity();" in script


def test_image_avatar_runtime_exposes_mode_hooks():
    script = _script_text()

    assert "const imageAvatarState = {" in script
    assert "function isImageAvatarMode()" in script
    assert "function applyImageAvatarSettings(config)" in script
    assert "function changeImageAvatarEmotion(emotion)" in script
    assert "function applyImageAvatarMouthValue(value)" in script
    assert "window.applyImageAvatarSettings = applyImageAvatarSettings;" in script


def test_live2d_loader_skips_model_when_image_avatar_mode_is_active():
    script = _script_text()

    assert "if (isImageAvatarMode())" in script
    assert "removeCurrentModelArtifacts();" in script
    assert "applyImageAvatarSettings(window.eneModelConfig);" in script


def test_live2d_loader_forces_reload_after_switching_back_from_image_avatar_mode():
    script = _script_text()

    assert "currentModelPath = '';\n        currentEmotionsBasePath = '';" in script


def test_image_avatar_mode_invalidates_pending_live2d_model_loads():
    script = _script_text()

    assert "currentModelLoadToken++;\n        removeCurrentModelArtifacts();" in script
    assert (
        "if ((typeof isImageAvatarMode === 'function' && isImageAvatarMode())) {\n"
        "            if (typeof model.destroy === 'function') {\n"
        "                model.destroy();\n"
        "            }\n"
        "            return;\n"
        "        }\n\n"
        "        if (characterDisposed || requestToken !== currentModelLoadToken)"
    ) in script


def test_stale_live2d_load_failure_does_not_show_error_in_image_avatar_mode():
    script = _script_text()

    assert (
        "} catch (error) {\n"
        "        if (characterDisposed || requestToken !== currentModelLoadToken || (typeof isImageAvatarMode === 'function' && isImageAvatarMode())) {\n"
        "            return;\n"
        "        }\n"
        "        currentModelFailedToken = requestToken;\n"
        "        window.notifyCompanionCharacterReady?.();\n"
        "        console.error(\"Failed to load Live2D model\");"
    ) in script


def test_expression_change_routes_to_image_avatar_in_image_mode():
    script = _script_text()

    assert "if (isImageAvatarMode())" in script
    assert "changeImageAvatarEmotion(emotion);" in script


def test_lipsync_routes_mouth_value_to_image_avatar_bounce():
    script = _script_text()

    assert "if (isImageAvatarMode())" in script
    assert "applyImageAvatarMouthValue(value);" in script


def test_apply_mouth_pose_routes_image_avatar_before_live2d_mouth_state():
    script = _script_text()

    assert (
        "const poseSource = normalizeMouthPoseSource(pose.source);\n"
        "    const open = normalizeMouthPoseNumber(Number(pose.open));\n"
        "    if (typeof window.updateExpressiveSpeechMotionEnergy === 'function') {\n"
        "        window.updateExpressiveSpeechMotionEnergy(open);\n"
        "    }\n\n"
        "    if (typeof isImageAvatarMode === 'function' && isImageAvatarMode()) {\n"
        "        applyImageAvatarMouthValue(open);\n"
        "        return;\n"
        "    }\n\n"
        "    lastSpeechAt = performance.now();"
    ) in script


def test_live2d_parameter_button_hides_in_image_avatar_mode():
    script = _script_text()

    assert "function syncLive2DParameterVisibilityForAvatarMode()" in script
    assert "live2dParametersButton.style.display = isImageAvatarMode() ? 'none' : 'inline-flex';" in script


def test_image_avatar_runtime_falls_back_to_normal_emotion_image():
    result = _run_image_avatar_runtime_case(
        """
applyImageAvatarSettings({
    avatarMode: 'image',
    imageAvatar: {
        images: {
            normal: 'normal.png',
        },
    },
});
result = {
    joy: getImageAvatarImageForEmotion('joy'),
    normal: getImageAvatarImageForEmotion('normal'),
};
"""
    )

    assert result == {
        "joy": "normal.png",
        "normal": "normal.png",
    }


def test_image_avatar_mouth_value_bounces_y_without_changing_saved_placement():
    result = _run_image_avatar_runtime_case(
        """
applyImageAvatarSettings({
    avatarMode: 'image',
    imageAvatar: {
        images: {
            normal: 'normal.png',
        },
        placement: {
            scale: 1.5,
            xPercent: 25,
            yPercent: 75,
        },
    },
});
const before = {
    baseX: imageAvatarState.baseX,
    baseY: imageAvatarState.baseY,
    scale: imageAvatarState.scale,
    spriteY: imageAvatarState.sprite.y,
};
applyImageAvatarMouthValue(0.5);
const during = {
    baseX: imageAvatarState.baseX,
    baseY: imageAvatarState.baseY,
    scale: imageAvatarState.scale,
    spriteY: imageAvatarState.sprite.y,
};
applyImageAvatarMouthValue(0);
const after = {
    baseX: imageAvatarState.baseX,
    baseY: imageAvatarState.baseY,
    scale: imageAvatarState.scale,
    spriteY: imageAvatarState.sprite.y,
};
result = { before, during, after };
"""
    )

    assert result == {
        "before": {"baseX": 250, "baseY": 600, "scale": 1.5, "spriteY": 600},
        "during": {"baseX": 250, "baseY": 600, "scale": 1.5, "spriteY": 595},
        "after": {"baseX": 250, "baseY": 600, "scale": 1.5, "spriteY": 600},
    }


def test_image_avatar_settings_preview_emotion_uses_selected_image_and_keeps_runtime_changes():
    result = _run_image_avatar_runtime_case(
        """
applyImageAvatarSettings({
    avatarMode: 'image',
    imageAvatarPreviewEmotion: 'smile',
    imageAvatar: {
        images: {
            normal: {
                path: 'normal.png',
                storageKey: 'avatar_images/sample/normal.png',
                placement: {
                    scale: 1,
                    xPercent: 50,
                    yPercent: 50,
                },
            },
            smile: {
                path: 'smile.png',
                storageKey: 'avatar_images/sample/smile.png',
                placement: {
                    scale: 1.4,
                    xPercent: 25,
                    yPercent: 75,
                },
            },
        },
    },
});
const preview = {
    emotion: imageAvatarState.currentEmotion,
    texturePath: imageAvatarState.sprite.texture.path,
    baseX: imageAvatarState.baseX,
    baseY: imageAvatarState.baseY,
    scale: imageAvatarState.scale,
};
changeImageAvatarEmotion('normal');
const runtime = {
    emotion: imageAvatarState.currentEmotion,
    texturePath: imageAvatarState.sprite.texture.path,
    baseX: imageAvatarState.baseX,
    baseY: imageAvatarState.baseY,
    scale: imageAvatarState.scale,
};
result = { preview, runtime };
"""
    )

    assert result == {
        "preview": {
            "emotion": "smile",
            "texturePath": "smile.png",
            "baseX": 250,
            "baseY": 600,
            "scale": 1.4,
        },
        "runtime": {
            "emotion": "normal",
            "texturePath": "normal.png",
            "baseX": 500,
            "baseY": 400,
            "scale": 1,
        },
    }


def test_image_avatar_texture_error_removes_sprite_and_shows_error_text():
    result = _run_image_avatar_runtime_case(
        """
let errorCallback = null;
PIXI.Texture.from = (path) => ({
    path,
    baseTexture: {
        on(eventName, callback) {
            if (eventName === 'error') {
                errorCallback = callback;
            }
        },
    },
});
applyImageAvatarSettings({
    avatarMode: 'image',
    imageAvatar: {
        images: {
            normal: 'missing.png',
        },
    },
});
const registered = Boolean(errorCallback);
if (errorCallback) {
    errorCallback(new Error('missing file'));
}
result = {
    registered,
    spriteRemoved: imageAvatarState.sprite === null,
    errorTextShown: Boolean(imageAvatarState.errorText),
    childCount: app.stage.children.length,
};
"""
    )

    assert result == {
        "registered": True,
        "spriteRemoved": True,
        "errorTextShown": True,
        "childCount": 1,
    }


def test_image_avatar_texture_error_listener_is_bound_once_per_texture():
    result = _run_image_avatar_runtime_case(
        """
let listenerCount = 0;
const texture = {
    path: 'normal.png',
    baseTexture: {
        on(eventName, callback) {
            if (eventName === 'error') {
                listenerCount += 1;
            }
        },
    },
};
PIXI.Texture.from = () => texture;
applyImageAvatarSettings({
    avatarMode: 'image',
    imageAvatar: {
        images: {
            normal: 'normal.png',
        },
    },
});
changeImageAvatarEmotion('normal');
changeImageAvatarEmotion('normal');
result = { listenerCount };
"""
    )

    assert result == {"listenerCount": 1}


def test_image_avatar_repeated_texture_failure_keeps_error_visible():
    result = _run_image_avatar_runtime_case(
        """
let errorCallback = null;
let listenerCount = 0;
const failedTexture = {
    path: 'missing.png',
    baseTexture: {
        on(eventName, callback) {
            if (eventName === 'error') {
                listenerCount += 1;
                errorCallback = callback;
            }
        },
    },
};
PIXI.Texture.from = () => failedTexture;
applyImageAvatarSettings({
    avatarMode: 'image',
    imageAvatar: {
        images: {
            normal: 'missing.png',
        },
    },
});
if (errorCallback) {
    errorCallback(new Error('missing file'));
}
const afterFirstFailure = {
    listenerCount,
    spriteRemoved: imageAvatarState.sprite === null,
    errorTextShown: Boolean(imageAvatarState.errorText),
};
applyImageAvatarSettings({
    avatarMode: 'image',
    imageAvatar: {
        images: {
            normal: 'missing.png',
        },
    },
});
const afterRetry = {
    listenerCount,
    spriteRemoved: imageAvatarState.sprite === null,
    errorTextShown: Boolean(imageAvatarState.errorText),
};
result = { afterFirstFailure, afterRetry };
"""
    )

    assert result == {
        "afterFirstFailure": {
            "listenerCount": 1,
            "spriteRemoved": True,
            "errorTextShown": True,
        },
        "afterRetry": {
            "listenerCount": 1,
            "spriteRemoved": True,
            "errorTextShown": True,
        },
    }


def test_image_avatar_failed_texture_path_can_recover_with_new_texture():
    result = _run_image_avatar_runtime_case(
        """
let errorCallback = null;
let mode = 'fail';
const textureCalls = [];
const failedTexture = {
    path: 'avatar.png',
    baseTexture: {
        on(eventName, callback) {
            if (eventName === 'error') {
                errorCallback = callback;
            }
        },
    },
};
const recoveredTexture = {
    path: 'avatar.png',
    baseTexture: {},
};
PIXI.Texture.from = (path) => {
    textureCalls.push(path);
    return mode === 'fail' ? failedTexture : recoveredTexture;
};
const config = {
    avatarMode: 'image',
    imageAvatar: {
        images: {
            normal: 'avatar.png',
        },
    },
};
applyImageAvatarSettings(config);
if (errorCallback) {
    errorCallback(new Error('missing file'));
}
const afterFailure = {
    spriteRemoved: imageAvatarState.sprite === null,
    errorTextShown: Boolean(imageAvatarState.errorText),
};
mode = 'recover';
applyImageAvatarSettings(config);
const afterRecovery = {
    textureCalls,
    spriteTexturePath: imageAvatarState.sprite && imageAvatarState.sprite.texture.path,
    errorTextShown: Boolean(imageAvatarState.errorText),
};
result = { afterFailure, afterRecovery };
"""
    )

    assert result == {
        "afterFailure": {
            "spriteRemoved": True,
            "errorTextShown": True,
        },
        "afterRecovery": {
            "textureCalls": ["avatar.png", "avatar.png"],
            "spriteTexturePath": "avatar.png",
            "errorTextShown": False,
        },
    }


def test_image_avatar_failed_cached_texture_can_recover_when_it_becomes_valid():
    result = _run_image_avatar_runtime_case(
        """
let errorCallback = null;
const textureCalls = [];
const cachedTexture = {
    path: 'avatar.png',
    valid: false,
    baseTexture: {
        valid: false,
        on(eventName, callback) {
            if (eventName === 'error') {
                errorCallback = callback;
            }
        },
    },
};
PIXI.Texture.from = (path) => {
    textureCalls.push(path);
    return cachedTexture;
};
const config = {
    avatarMode: 'image',
    imageAvatar: {
        images: {
            normal: 'avatar.png',
        },
    },
};
applyImageAvatarSettings(config);
if (errorCallback) {
    errorCallback(new Error('missing file'));
}
const afterFailure = {
    spriteRemoved: imageAvatarState.sprite === null,
    errorTextShown: Boolean(imageAvatarState.errorText),
};
cachedTexture.valid = true;
cachedTexture.baseTexture.valid = true;
applyImageAvatarSettings(config);
const afterRecovery = {
    textureCalls,
    spriteTexturePath: imageAvatarState.sprite && imageAvatarState.sprite.texture.path,
    errorTextShown: Boolean(imageAvatarState.errorText),
};
result = { afterFailure, afterRecovery };
"""
    )

    assert result == {
        "afterFailure": {
            "spriteRemoved": True,
            "errorTextShown": True,
        },
        "afterRecovery": {
            "textureCalls": ["avatar.png", "avatar.png"],
            "spriteTexturePath": "avatar.png",
            "errorTextShown": False,
        },
    }


def test_head_pat_uses_whole_image_avatar_sprite_bounds_in_image_mode():
    result = _run_head_pat_runtime_case(
        """
window.imageMode = true;
headPatActiveEmotion = 'pat_start';
headPatEndEmotion = 'pat_end';
currentEmotionTag = 'normal';
imageAvatarState.sprite = {
    getBounds() {
        return { x: 100, y: 80, width: 240, height: 360 };
    },
};
const inside = isHeadPatPoint(220, 250);
const outside = isHeadPatPoint(360, 250);
let prevented = false;
const eventTarget = {
    setPointerCapture() {},
    releasePointerCapture() {},
};
onHeadPatPointerDown({
    pointerType: 'mouse',
    button: 0,
    pointerId: 7,
    clientX: 220,
    clientY: 250,
    target: eventTarget,
    preventDefault() {
        prevented = true;
    },
});
onHeadPatPointerUp({
    pointerId: 7,
    target: eventTarget,
});
result = {
    inside,
    outside,
    prevented,
    isHeadPatting,
};
"""
    )

    assert result == {
        "inside": True,
        "outside": False,
        "prevented": True,
        "isHeadPatting": False,
        "changeCalls": [
            {"emotion": "pat_start", "options": {"durationMs": 180}},
            {"emotion": "pat_end", "options": {"durationMs": 220}},
        ],
        "headPatCount": 0,  # 시각 실행부는 직접 횟수를 증가시키지 않는다.
        "timeoutCount": 2,  # 정지 포인터 갱신 예약과 종료 표정 복원 예약.
    }


def test_head_pat_offsets_are_smoothed_between_large_pose_changes():
    result = _run_head_pat_runtime_case(
        """
patOffsetsApplied = { angleX: 0, angleY: 0, bodyX: 0, eyeY: 0, breath: 0 };
const target = {
    angleX: 10,
    angleY: -8,
    bodyX: 6,
    eyeY: -0.3,
    breath: 0,
};
const first = smoothHeadPatOffsets(target, 16, true);
const second = smoothHeadPatOffsets(target, 16, true);
result = { first, second };
"""
    )

    assert 0 < result["first"]["angleX"] < 5
    assert -4 < result["first"]["angleY"] < 0
    assert 0 < result["first"]["bodyX"] < 3
    assert -0.2 < result["first"]["eyeY"] < 0
    assert result["first"]["angleX"] < result["second"]["angleX"] < 8
    assert result["first"]["angleY"] > result["second"]["angleY"] > -6
    assert result["first"]["bodyX"] < result["second"]["bodyX"] < 5


def test_head_pat_motion_blend_fades_in_more_slowly_than_expression_blend():
    result = _run_head_pat_runtime_case(
        """
patMotionBlend = 0;
patBlend = 1;
const firstFrame = updateHeadPatMotionBlend(16);
const secondFrame = updateHeadPatMotionBlend(16);
result = { firstFrame, secondFrame, patMotionBlend };
"""
    )

    assert 0 < result["firstFrame"] < 0.15
    assert result["firstFrame"] < result["secondFrame"] < 0.3
    assert result["patMotionBlend"] == result["secondFrame"]


def test_head_pat_offset_smoothing_preserves_z_axis_motion_channels():
    result = _run_head_pat_runtime_case(
        """
patOffsetsApplied = createEmptySyntheticGestureOffsets();
const target = {
    angleZ: -12,
    bodyY: 4,
    bodyZ: 5,
    eyeX: 0.12,
    rootXPercent: 0.6,
};
const first = smoothHeadPatOffsets(target, 16);
const second = smoothHeadPatOffsets(target, 16);
result = { first, second };
"""
    )

    assert result["first"]["angleZ"] < 0
    assert result["first"]["bodyY"] > 0
    assert result["first"]["bodyZ"] > 0
    assert result["first"]["eyeX"] > 0
    assert result["first"]["rootXPercent"] > 0
    assert result["first"]["angleZ"] > result["second"]["angleZ"] > -12
    assert result["first"]["bodyZ"] < result["second"]["bodyZ"] < 5


def test_head_pat_motion_hold_stays_active_until_release_offsets_settle():
    result = _run_head_pat_runtime_case(
        """
patMotionReturnActive = true;
patBlend = 0;
isHeadPatting = false;
lastNonPatTrackingState = { angleX: 2, angleY: -1, bodyX: 1.5, eyeY: 0.05, breath: 0 };
patOffsetsApplied = { angleX: 7, angleY: -6, bodyX: 5, eyeY: -0.25, breath: 0 };
const activeWithResidual = shouldKeepHeadPatMotionActive(false);
patOffsetsApplied = { angleX: 2.01, angleY: -1.01, bodyX: 1.51, eyeY: 0.051, breath: 0 };
const activeAfterSettled = shouldKeepHeadPatMotionActive(false);
result = {
    activeWithResidual,
    activeAfterSettled,
    patMotionReturnActive,
};
"""
    )

    assert result["activeWithResidual"] is True
    assert result["activeAfterSettled"] is False
    assert result["patMotionReturnActive"] is False


def test_head_pat_gesture_suppression_ducks_without_muting_motion():
    result = _run_head_pat_runtime_case(
        """
headPatGestureSuppression = 0;
const activeSuppression = updateHeadPatGestureSuppression(true, 1000);
const releaseSuppression = updateHeadPatGestureSuppression(false, 1000);
result = { activeSuppression, releaseSuppression };
"""
    )

    assert 0.33 <= result["activeSuppression"] <= 0.35
    assert result["releaseSuppression"] < 0.01


def test_head_pat_does_not_stop_builtin_motion_on_pointer_down():
    result = _run_head_pat_runtime_case(
        """
const calls = [];
globalThis.builtinAutoMotionState = { enabled: true };
window.live2dModel = { internalModel: {} };
stopBuiltinIdleMotion = function () {
    calls.push('stop');
    return true;
};
startBuiltinIdleMotion = function () {
    calls.push('start');
    return true;
};
headPatActiveEmotion = 'smile';
currentEmotionTag = 'normal';
window.live2dModel = {
    x: 100,
    y: 120,
    scale: { x: 1, y: 1 },
    width: 200,
    height: 300,
    getBounds() {
        return { x: 20, y: 20, width: 180, height: 280 };
    },
};
onHeadPatPointerDown({
    pointerType: 'mouse',
    button: 0,
    pointerId: 4,
    clientX: 100,
    clientY: 70,
    target: { setPointerCapture() {} },
    preventDefault() {},
});
result = { calls, isHeadPatting };
"""
    )

    assert result["calls"] == []
    assert result["isHeadPatting"] is True


def test_live2d_model_notifies_parameter_runtime_after_model_load():
    script = _script_text()

    assert "window.onLive2DParameterModelChanged(window.eneModelConfig);" in script
    assert "parameterOverrides" in script
    assert "modelKey" in script


def test_live2d_parameter_runtime_merges_dirty_removes_and_skips_invalid_values():
    result = _run_live2d_parameter_runtime_case(
        """
const calls = [];
const validIds = [
    'ParamDecorSaved',
    'ParamDecorDirty',
    'ParamDecorRemoved',
    'ParamDecorNonFinite',
];
window.live2dModel = {
    internalModel: {
        coreModel: {
            getParameterIndex: (paramId) => (
                paramId === 'ParamDecorVirtualMissing'
                    ? validIds.length
                    : validIds.indexOf(paramId)
            ),
            getParameterCount: () => validIds.length,
            setParameterValueById: (paramId, value) => calls.push([paramId, value]),
        },
    },
};

live2dParameterState.values = {
    ParamDecorSaved: 1,
    ParamDecorDirty: 2,
    ParamDecorRemoved: 3,
    ParamDecorNonFinite: 'not-a-number',
    ParamDecorVirtualMissing: 4,
};
live2dParameterState.dirtyValues = {
    ParamDecorDirty: 20,
};
live2dParameterState.removedValues = new Set(['ParamDecorRemoved']);

window.applyLive2DParameterOverrides();
result = { calls };
"""
    )

    assert result == {
        "calls": [
            ["ParamDecorSaved", 1],
            ["ParamDecorDirty", 20],
        ],
    }


def test_live2d_parameter_runtime_never_applies_expression_sensitive_overrides():
    result = _run_live2d_parameter_runtime_case(
        """
const calls = [];
const validIds = ['ParamRibbon', 'ParamEyeLOpen', 'ParamMouthOpenY', 'ParamAngleX'];
window.live2dModel = {
    internalModel: {
        coreModel: {
            getParameterIndex: (paramId) => validIds.indexOf(paramId),
            getParameterCount: () => validIds.length,
            setParameterValueById: (paramId, value) => calls.push([paramId, value]),
        },
    },
};

live2dParameterState.values = {
    ParamRibbon: 0.8,
    ParamEyeLOpen: 0,
    ParamMouthOpenY: 1,
    ParamAngleX: 30,
};

window.applyLive2DParameterOverrides();
result = { calls };
"""
    )

    assert result == {
        "calls": [["ParamRibbon", 0.8]],
    }


def test_live2d_parameter_runtime_hooks_each_model_once_and_ignores_stale_hooks():
    result = _run_live2d_parameter_runtime_case(
        """
function makeModel() {
    const coreModel = {
        calls: [],
        getParameterIndex: () => 0,
        getParameterCount: () => 1,
        setParameterValueById(paramId, value) {
            this.calls.push([paramId, value]);
        },
    };
    const internalModel = {
        coreModel,
        listeners: [],
        on(eventName, callback) {
            if (eventName === 'beforeModelUpdate') {
                this.listeners.push(callback);
            }
        },
    };
    return { internalModel };
}

const modelA = makeModel();
const modelB = makeModel();

window.live2dModel = modelA;
window.onLive2DParameterModelChanged({
    modelKey: 'A',
    parameterOverrides: { values: { ParamDecor: 1 } },
});

window.live2dModel = modelB;
window.onLive2DParameterModelChanged({
    modelKey: 'B',
    parameterOverrides: { values: { ParamDecor: 2 } },
});

window.live2dModel = modelA;
window.onLive2DParameterModelChanged({
    modelKey: 'A-again',
    parameterOverrides: { values: { ParamDecor: 3 } },
});

window.live2dModel = modelB;
window.onLive2DParameterModelChanged({
    modelKey: 'B-current',
    parameterOverrides: { values: { ParamDecor: 4 } },
});

const bCallCountBeforeStaleAUpdate = modelB.internalModel.coreModel.calls.length;
modelA.internalModel.listeners[0]();

result = {
    aListenerCount: modelA.internalModel.listeners.length,
    bCallsFromStaleAUpdate: modelB.internalModel.coreModel.calls.length - bCallCountBeforeStaleAUpdate,
};
"""
    )

    assert result == {
        "aListenerCount": 1,
        "bCallsFromStaleAUpdate": 0,
    }


def test_live2d_parameter_metadata_reads_getters_and_parameter_fallbacks():
    result = _run_live2d_parameter_runtime_case(
        """
const getterCoreModel = {
    getParameterIds: () => ['ParamDecorA', 'ParamEyeLOpen'],
    getParameterValueById: (paramId) => ({ ParamDecorA: 0.75, ParamEyeLOpen: 1 }[paramId]),
    getParameterDefaultValue: (index) => {
        if (typeof index !== 'number') throw new Error('index required');
        return [0.25, 1][index];
    },
    getParameterMinimumValue: (index) => {
        if (typeof index !== 'number') throw new Error('index required');
        return [-0.5, 0][index];
    },
    getParameterMaximumValue: (index) => {
        if (typeof index !== 'number') throw new Error('index required');
        return [1.5, 1][index];
    },
};
window.live2dModel = { internalModel: { coreModel: getterCoreModel } };
const getterMetadata = collectLive2DParameterMetadata();

const fallbackCoreModel = {
    _model: {
        parameters: {
            ids: ['ParamDecorB'],
            values: [0.4],
            defaultValues: [0.1],
            minimumValues: [0.2],
            maximumValues: [0.3],
        },
    },
};
window.live2dModel = { internalModel: { coreModel: fallbackCoreModel } };
const fallbackMetadata = collectLive2DParameterMetadata();

result = {
    getterMetadata,
    fallbackMetadata,
};
"""
    )

    assert result == {
        "getterMetadata": [
            {
                "id": "ParamDecorA",
                "current": 0.75,
                "default": 0.25,
                "min": -0.5,
                "max": 1.5,
                "recommended": True,
                "displayName": "",
                "groupId": "",
                "groupName": "",
            },
            {
                "id": "ParamEyeLOpen",
                "current": 1,
                "default": 1,
                "min": 0,
                "max": 1,
                "recommended": False,
                "displayName": "",
                "groupId": "",
                "groupName": "",
            },
        ],
        "fallbackMetadata": [
            {
                "id": "ParamDecorB",
                "current": 0.4,
                "default": 0.1,
                "min": 0.1,
                "max": 0.4,
                "recommended": True,
                "displayName": "",
                "groupId": "",
                "groupName": "",
            },
        ],
    }


def test_live2d_parameter_metadata_uses_display_info_from_model_config():
    result = _run_live2d_parameter_runtime_case(
        """
const coreModel = {
    getParameterIds: () => ['ParamRibbon', 'ParamEyeLOpen'],
    getParameterValueById: () => 0,
};
window.live2dModel = { internalModel: { coreModel } };
window.onLive2DParameterModelChanged({
    modelKey: 'model-a',
    parameterDisplayInfo: {
        parameters: {
            ParamRibbon: {
                name: '리본',
                groupId: 'ParamGroupDecor',
                groupName: '장식',
            },
            ParamEyeLOpen: {
                name: '왼쪽 눈 뜨기',
                groupId: 'ParamGroupEyes',
                groupName: '눈',
            },
        },
        groups: {
            ParamGroupDecor: { name: '장식' },
            ParamGroupEyes: { name: '눈' },
        },
    },
});

result = collectLive2DParameterMetadata();
"""
    )

    assert result == [
        {
            "id": "ParamRibbon",
            "current": 0,
            "default": 0,
            "min": -1,
            "max": 1,
            "recommended": True,
            "displayName": "리본",
            "groupId": "ParamGroupDecor",
            "groupName": "장식",
        },
        {
            "id": "ParamEyeLOpen",
            "current": 0,
            "default": 0,
            "min": -1,
            "max": 1,
            "recommended": False,
            "displayName": "왼쪽 눈 뜨기",
            "groupId": "ParamGroupEyes",
            "groupName": "눈",
        },
    ]


def test_live2d_parameter_save_payload_keeps_only_saved_dirty_and_favorites_values():
    result = _run_live2d_parameter_runtime_case(
        """
live2dParameterState.metadata = [
    { id: 'ParamVisibleOnly', current: 0.5, default: 0, min: -1, max: 1, recommended: true },
    { id: 'ParamSaved', current: 0.2, default: 0, min: -1, max: 1, recommended: true },
    { id: 'ParamDirty', current: 0.3, default: 0, min: -1, max: 1, recommended: true },
    { id: 'ParamRemoved', current: 0.4, default: 0, min: -1, max: 1, recommended: true },
];
live2dParameterState.values = { ParamSaved: 1, ParamRemoved: 2 };
live2dParameterState.dirtyValues = { ParamDirty: 3 };
live2dParameterState.removedValues = new Set(['ParamRemoved']);
live2dParameterState.favorites = new Set(['ParamVisibleOnly', 'ParamDirty']);

result = buildLive2DParameterSavePayload();
"""
    )

    assert result == {
        "values": {
            "ParamSaved": 1,
            "ParamDirty": 3,
        },
        "favorites": ["ParamVisibleOnly", "ParamDirty"],
    }


def test_live2d_parameter_save_payload_drops_expression_sensitive_parameters():
    result = _run_live2d_parameter_runtime_case(
        """
live2dParameterState.values = {
    ParamRibbon: 0.75,
    ParamEyeLOpen: 0,
    ParamMouthOpenY: 1,
};
live2dParameterState.dirtyValues = {
    ParamAngleX: 20,
    ParamHat: 0.5,
};
live2dParameterState.favorites = new Set(['ParamRibbon', 'ParamEyeLOpen', 'ParamHat']);

result = buildLive2DParameterSavePayload();
"""
    )

    assert result == {
        "values": {
            "ParamRibbon": 0.75,
            "ParamHat": 0.5,
        },
        "favorites": ["ParamRibbon", "ParamHat"],
    }


def test_live2d_parameter_same_model_update_preserves_unsaved_edits():
    result = _run_live2d_parameter_runtime_case(
        """
const calls = [];
window.live2dModel = {
    internalModel: {
        coreModel: {
            getParameterIndex: () => 0,
            getParameterCount: () => 3,
            setParameterValueById: (paramId, value) => calls.push([paramId, value]),
        },
    },
};

window.onLive2DParameterModelChanged({
    modelKey: 'same-model',
    parameterOverrides: {
        values: { ParamSaved: 1 },
        favorites: ['ParamSaved'],
    },
});
live2dParameterState.dirtyValues = { ParamDirty: 2 };
live2dParameterState.removedValues = new Set(['ParamRemoved']);
live2dParameterState.favorites.add('ParamLocalFavorite');

window.onLive2DParameterModelChanged({
    modelKey: 'same-model',
    parameterOverrides: {
        values: { ParamSaved: 10 },
        favorites: ['ParamNewFavorite'],
    },
});
const sameModel = {
    values: live2dParameterState.values,
    favorites: Array.from(live2dParameterState.favorites),
    dirtyValues: live2dParameterState.dirtyValues,
    removedValues: Array.from(live2dParameterState.removedValues),
    payload: buildLive2DParameterSavePayload(),
};

window.onLive2DParameterModelChanged({
    modelKey: 'other-model',
    parameterOverrides: {
        values: { ParamOtherSaved: 3 },
        favorites: ['ParamOtherSaved'],
    },
});

result = {
    sameModel,
    changedModel: {
        values: live2dParameterState.values,
        favorites: Array.from(live2dParameterState.favorites),
        dirtyValues: live2dParameterState.dirtyValues,
        removedValues: Array.from(live2dParameterState.removedValues),
    },
};
"""
    )

    assert result == {
        "sameModel": {
            "values": {"ParamSaved": 10},
            "favorites": ["ParamSaved", "ParamLocalFavorite"],
            "dirtyValues": {"ParamDirty": 2},
            "removedValues": ["ParamRemoved"],
            "payload": {
                "values": {
                    "ParamSaved": 10,
                    "ParamDirty": 2,
                },
                "favorites": ["ParamSaved", "ParamLocalFavorite"],
            },
        },
        "changedModel": {
            "values": {"ParamOtherSaved": 3},
            "favorites": ["ParamOtherSaved"],
            "dirtyValues": {},
            "removedValues": [],
        },
    }


def test_live2d_parameter_same_model_update_preserves_unsaved_favorite_add():
    result = _run_live2d_parameter_runtime_case(
        """
window.onLive2DParameterModelChanged({
    modelKey: 'model-a',
    parameterOverrides: { values: {}, favorites: ['ParamSavedFavorite'] },
});
live2dParameterState.favorites.add('ParamLocalFavorite');

window.onLive2DParameterModelChanged({
    modelKey: 'model-a',
    parameterOverrides: { values: {}, favorites: ['ParamSavedFavorite'] },
});

result = {
    favorites: Array.from(live2dParameterState.favorites),
    payload: buildLive2DParameterSavePayload(),
};
"""
    )

    assert result == {
        "favorites": ["ParamSavedFavorite", "ParamLocalFavorite"],
        "payload": {
            "values": {},
            "favorites": ["ParamSavedFavorite", "ParamLocalFavorite"],
        },
    }


def test_live2d_parameter_same_model_update_preserves_unsaved_favorite_removal():
    result = _run_live2d_parameter_runtime_case(
        """
window.onLive2DParameterModelChanged({
    modelKey: 'model-a',
    parameterOverrides: { values: {}, favorites: ['ParamSavedFavorite', 'ParamOtherFavorite'] },
});
live2dParameterState.favorites.delete('ParamSavedFavorite');

window.onLive2DParameterModelChanged({
    modelKey: 'model-a',
    parameterOverrides: { values: {}, favorites: ['ParamSavedFavorite', 'ParamOtherFavorite'] },
});

result = {
    favorites: Array.from(live2dParameterState.favorites),
    payload: buildLive2DParameterSavePayload(),
};
"""
    )

    assert result == {
        "favorites": ["ParamOtherFavorite"],
        "payload": {
            "values": {},
            "favorites": ["ParamOtherFavorite"],
        },
    }


def test_live2d_parameter_changed_model_resets_favorites_from_config():
    result = _run_live2d_parameter_runtime_case(
        """
window.onLive2DParameterModelChanged({
    modelKey: 'model-a',
    parameterOverrides: { values: {}, favorites: ['ParamSavedFavorite'] },
});
live2dParameterState.favorites.add('ParamLocalFavorite');
live2dParameterState.favorites.delete('ParamSavedFavorite');

window.onLive2DParameterModelChanged({
    modelKey: 'model-b',
    parameterOverrides: { values: {}, favorites: ['ParamModelBFavorite'] },
});

result = {
    favorites: Array.from(live2dParameterState.favorites),
    payload: buildLive2DParameterSavePayload(),
};
"""
    )

    assert result == {
        "favorites": ["ParamModelBFavorite"],
        "payload": {
            "values": {},
            "favorites": ["ParamModelBFavorite"],
        },
    }


def test_live2d_parameter_changed_model_migrates_legacy_pinned_config_to_favorites():
    result = _run_live2d_parameter_runtime_case(
        """
window.onLive2DParameterModelChanged({
    modelKey: 'model-a',
    parameterOverrides: { values: {}, pinned: ['ParamAccessoryFavorite'] },
});

result = {
    favorites: Array.from(live2dParameterState.favorites),
    payload: buildLive2DParameterSavePayload(),
    aliasAvailable: window.setLive2DParameterInspectorPinned === window.setLive2DParameterInspectorFavorite,
};
"""
    )

    assert result == {
        "favorites": ["ParamAccessoryFavorite"],
        "payload": {
            "values": {},
            "favorites": ["ParamAccessoryFavorite"],
        },
        "aliasAvailable": True,
    }


def test_live2d_parameter_input_updates_row_without_replacing_list():
    result = _run_live2d_parameter_runtime_case(
        """
function makeElement(tagName) {
    return {
        tagName,
        children: [],
        listeners: {},
        attributes: {},
        className: '',
        textContent: '',
        type: '',
        value: '',
        min: '',
        max: '',
        step: '',
        disabled: false,
        classList: {
            toggle() {},
        },
        setAttribute(name, value) {
            this.attributes[name] = String(value);
        },
        addEventListener(name, callback) {
            this.listeners[name] = callback;
        },
        appendChild(child) {
            this.children.push(child);
            return child;
        },
        replaceChildren(...children) {
            this.children = children;
        },
    };
}

const elements = {
    'live2d-parameters-list': makeElement('div'),
    'live2d-parameters-search': makeElement('input'),
    'live2d-parameters-reset-btn': makeElement('button'),
    'live2d-parameters-save-btn': makeElement('button'),
};
document = {
    getElementById: (id) => elements[id] || null,
    createElement: makeElement,
};
const calls = [];
window.live2dModel = {
    internalModel: {
        coreModel: {
            setParameterValueById: (paramId, value) => calls.push([paramId, value]),
        },
    },
};
live2dParameterState.metadataStatus = 'ready';
live2dParameterState.metadata = [
    { id: 'ParamDecor', current: 0.2, default: 0, min: -1, max: 1, recommended: true },
];

renderLive2DParameterInspector();
const firstRow = elements['live2d-parameters-list'].children[0];
const controls = firstRow.children[1];
const range = controls.children[0];
const number = controls.children[1];
range.value = '0.7';
range.listeners.input();

result = {
    sameRow: elements['live2d-parameters-list'].children[0] === firstRow,
    rowCount: elements['live2d-parameters-list'].children.length,
    rangeValue: range.value,
    numberValue: number.value,
    dirtyValues: live2dParameterState.dirtyValues,
    metadataCurrent: live2dParameterState.metadata[0].current,
    calls,
};
"""
    )

    assert result == {
        "sameRow": True,
        "rowCount": 1,
        "rangeValue": "0.7",
        "numberValue": "0.7",
        "dirtyValues": {"ParamDecor": 0.7},
        "metadataCurrent": 0.7,
        "calls": [["ParamDecor", 0.7]],
    }


def test_live2d_parameter_save_refuses_empty_model_key_without_clearing_dirty_state():
    result = _run_live2d_parameter_runtime_case(
        """
const calls = [];
const toasts = [];
window.showToast = (message, type) => toasts.push([message, type]);
window.pyBridge = {
    save_live2d_parameter_overrides: (modelKey, payload) => calls.push([modelKey, payload]),
};
live2dParameterState.modelKey = '';
live2dParameterState.metadataStatus = 'ready';
live2dParameterState.values = { ParamSaved: 1 };
live2dParameterState.dirtyValues = { ParamDirty: 2 };
live2dParameterState.removedValues = new Set(['ParamRemoved']);

saveLive2DParameterOverrides();

result = {
    calls,
    toasts,
    values: live2dParameterState.values,
    dirtyValues: live2dParameterState.dirtyValues,
    removedValues: Array.from(live2dParameterState.removedValues),
};
"""
    )

    assert result == {
        "calls": [],
        "toasts": [["모델을 먼저 선택해야 저장할 수 있습니다.", "error"]],
        "values": {"ParamSaved": 1},
        "dirtyValues": {"ParamDirty": 2},
        "removedValues": ["ParamRemoved"],
    }


def test_live2d_parameter_save_refuses_non_ready_status_and_missing_bridge():
    result = _run_live2d_parameter_runtime_case(
        """
const toasts = [];
window.showToast = (message, type) => toasts.push([message, type]);

live2dParameterState.metadataStatus = 'idle';
saveLive2DParameterOverrides();
const afterIdle = {
    toasts: toasts.slice(),
};

toasts.length = 0;
live2dParameterState.modelKey = 'model-a';
live2dParameterState.metadataStatus = 'ready';
window.pyBridge = {};
saveLive2DParameterOverrides();

result = {
    afterIdle,
    afterMissingBridge: {
        toasts: toasts.slice(),
    },
};
"""
    )

    assert result["afterIdle"]["toasts"] == [["파라미터 목록을 먼저 불러와야 합니다.", "error"]]
    assert result["afterMissingBridge"]["toasts"] == [["저장 브리지를 사용할 수 없습니다.", "error"]]


def test_live2d_parameter_reset_removes_saved_param_and_restores_default():
    result = _run_live2d_parameter_runtime_case(
        """
const calls = [];
window.live2dModel = {
    internalModel: {
        coreModel: {
            setParameterValueById: (paramId, value) => calls.push([paramId, value]),
        },
    },
};
live2dParameterState.metadata = [
    { id: 'ParamSaved', current: 0.8, default: 0.1, min: -1, max: 1, recommended: true },
];
live2dParameterState.metadataStatus = 'ready';
live2dParameterState.values = { ParamSaved: 0.8 };
live2dParameterState.dirtyValues = { ParamSaved: 0.9 };
live2dParameterState.removedValues = new Set();

resetLive2DParameterOverride('ParamSaved');

result = {
    values: live2dParameterState.values,
    dirtyValues: live2dParameterState.dirtyValues,
    removedValues: Array.from(live2dParameterState.removedValues),
    metadataCurrent: live2dParameterState.metadata[0].current,
    calls,
    payload: buildLive2DParameterSavePayload(),
};
"""
    )

    assert result == {
        "values": {},
        "dirtyValues": {},
        "removedValues": ["ParamSaved"],
        "metadataCurrent": 0.1,
        "calls": [["ParamSaved", 0.1]],
        "payload": {
            "values": {},
            "favorites": [],
        },
    }


def test_live2d_parameter_button_prefers_native_inspector_when_bridge_available():
    result = _run_live2d_parameter_runtime_case(
        """
const calls = [];
const button = {
    listeners: {},
    addEventListener(name, callback) {
        this.listeners[name] = callback;
    },
};
const panel = {
    classList: {
        toggle() {},
    },
};
window.pyBridge = {
    open_live2d_parameter_inspector: () => calls.push('native'),
};
document = {
    getElementById: (id) => ({
        'live2d-parameters-floating-btn': button,
        'live2d-parameters-panel': panel,
    }[id] || null),
};

bindLive2DParameterEvents();
button.listeners.click();

result = {
    calls,
    panelOpen: live2dParameterState.panelOpen,
};
"""
    )

    assert result == {
        "calls": ["native"],
        "panelOpen": False,
    }


def test_live2d_parameter_native_inspector_commands_update_runtime_state():
    result = _run_live2d_parameter_runtime_case(
        """
const calls = [];
window.live2dModel = {
    internalModel: {
        coreModel: {
            setParameterValueById: (paramId, value) => calls.push([paramId, value]),
        },
    },
};
live2dParameterState.metadataStatus = 'ready';
live2dParameterState.modelKey = 'model-a';
live2dParameterState.metadata = [
    { id: 'ParamRibbon', current: 0.2, default: 0, min: 0, max: 1, recommended: true },
    { id: 'ParamMouthOpenY', current: 0.3, default: 0, min: 0, max: 1, recommended: false },
];
live2dParameterState.values = { ParamRibbon: 0.2 };
live2dParameterState.favorites = new Set();
live2dParameterState.dirtyValues = {};
live2dParameterState.removedValues = new Set();

const before = JSON.parse(window.getLive2DParameterInspectorSnapshot());
const changed = window.setLive2DParameterInspectorValue('ParamRibbon', 0.75);
const blocked = window.setLive2DParameterInspectorValue('ParamMouthOpenY', 0.9);
window.setLive2DParameterInspectorFavorite('ParamRibbon', true);
window.resetLive2DParameterInspectorValue('ParamRibbon');
const after = JSON.parse(window.getLive2DParameterInspectorSnapshot());

result = {
    beforeStatus: before.metadataStatus,
    beforeModelKey: before.modelKey,
    beforeCount: before.metadata.length,
    changed,
    blocked,
    calls,
    afterFavorite: after.favorites,
    afterValues: after.savePayload.values,
    afterRemoved: Array.from(live2dParameterState.removedValues),
    afterCurrent: after.metadata.find((item) => item.id === 'ParamRibbon').current,
};
"""
    )

    assert result == {
        "beforeStatus": "ready",
        "beforeModelKey": "model-a",
        "beforeCount": 2,
        "changed": True,
        "blocked": False,
        "calls": [["ParamRibbon", 0.75], ["ParamRibbon", 0]],
        "afterFavorite": ["ParamRibbon"],
        "afterValues": {},
        "afterRemoved": ["ParamRibbon"],
        "afterCurrent": 0,
    }


def test_live2d_parameter_native_value_update_does_not_rerender_dom_panel():
    result = _run_live2d_parameter_runtime_case(
        """
let renderCalls = 0;
renderLive2DParameterInspector = () => {
    renderCalls += 1;
};
window.live2dModel = {
    internalModel: {
        coreModel: {
            setParameterValueById() {},
        },
    },
};
live2dParameterState.metadataStatus = 'ready';
live2dParameterState.metadata = [
    { id: 'ParamRibbon', current: 0.2, default: 0, min: 0, max: 1, recommended: true },
];
live2dParameterState.values = {};
live2dParameterState.dirtyValues = {};
live2dParameterState.removedValues = new Set();

const changed = window.setLive2DParameterInspectorValue('ParamRibbon', 0.75);

result = {
    changed,
    renderCalls,
    current: live2dParameterState.metadata[0].current,
    dirtyValues: live2dParameterState.dirtyValues,
};
"""
    )

    assert result == {
        "changed": True,
        "renderCalls": 0,
        "current": 0.75,
        "dirtyValues": {"ParamRibbon": 0.75},
    }


def test_reroll_and_inline_edit_restore_pending_when_bridge_call_fails():
    script = _script_text()

    reroll_block = re.search(
        r"setRequestPending\(true\);\s*dispatchBridgeCall\(\(\) => \{\s*window\.pyBridge\.reroll_last_response\(\);",
        script,
    )
    edit_block = re.search(
        r"setRequestPending\(true\);\s*dispatchBridgeCall\(\(\) => \{\s*window\.pyBridge\.edit_last_user_message\(trimmed\);",
        script,
    )

    assert reroll_block
    assert edit_block
    assert "setRequestPending(false);" in script
    assert "shouldReplaceNextAssistant = false;" in script


def test_chat_script_defines_typing_effect_speed_guards():
    script = _script_text()
    assert "const MESSAGE_TYPING_BASE_INTERVAL_MS =" in script
    assert "const MESSAGE_TYPING_MAX_DURATION_MS =" in script


def test_chat_script_exposes_builtin_idle_runtime_hook():
    script = _script_text()
    assert "window.setBuiltinIdleMotionEnabled = function" in script
    assert "builtinAutoMotionState.enabled" in script


def test_chat_script_exposes_auto_eye_blink_runtime_hook():
    script = _script_text()
    assert "window.setAutoEyeBlinkEnabled = function" in script
    assert "autoEyeBlinkState.enabled" in script


def test_chat_script_starts_builtin_idle_only_when_enabled():
    script = _script_text()
    assert "if (builtinAutoMotionState.enabled)" in script
    assert "model.motion('Idle');" in script


def test_chat_script_defines_builtin_idle_start_stop_helpers():
    script = _script_text()
    assert "function startBuiltinIdleMotion(" in script
    assert "function stopBuiltinIdleMotion(" in script


def test_chat_script_blocks_motion_manager_idle_group_when_builtin_idle_is_disabled():
    script = _script_text()
    assert "const BUILTIN_IDLE_GROUP_DISABLED =" in script
    assert "motionManager.groups.idle = BUILTIN_IDLE_GROUP_DISABLED;" in script
    assert "motionManager.groups.idle = builtinAutoMotionState.idleGroupName;" in script


def test_chat_script_disables_and_restores_builtin_breath_when_builtin_idle_toggles():
    script = _script_text()
    assert "builtinAutoMotionState.breath = null;" in script
    assert "function syncBuiltinNaturalBreath(" in script
    assert "syncBuiltinAutoMotionComponent(internalModel, 'breath', enabled)" in script


def test_chat_script_runs_idle_motion_without_dynamic_mode_toggle():
    script = _script_text()
    assert "window.setIdleMotionDynamic = function" not in script
    assert "idleMotionDynamicMode" not in script
    assert "const breathWave = Math.sin(idleMotionPhase * 1.1 + 0.35);" in script
    assert "breath: Math.max(-1, Math.min(1, breathWave * idleMotionBreath))" in script
    assert "const IDLE_MOTION_BASE_BREATH = 1.0;" in script


def test_chat_script_disables_and_restores_builtin_physics_when_builtin_idle_toggles():
    script = _script_text()
    assert "builtinAutoMotionState.physics = null;" in script
    assert "function syncBuiltinAutoMotionComponent(" in script
    assert "function syncBuiltinAutoMotionComponents(" in script
    assert "internalModel[propertyName] = null;" in script
    assert "internalModel[propertyName] = builtinAutoMotionState[propertyName];" in script
    assert "syncBuiltinAutoMotionComponent(internalModel, 'physics', enabled)" in script


def test_chat_script_captures_and_toggles_builtin_eye_blink_separately():
    script = _script_text()
    assert "builtinInstance: null," in script
    assert "function captureBuiltinEyeBlinkInstance(" in script
    assert "function syncAutoEyeBlinkMode(" in script
    assert "internalModel.eyeBlink = autoEyeBlinkState.builtinInstance;" in script
    assert "internalModel.eyeBlink = null;" in script


def test_chat_script_defines_fallback_auto_eye_blink_runtime():
    script = _script_text()
    assert "function createAutoEyeBlinkRuntimeState()" in script
    assert "function scheduleNextAutoEyeBlink(" in script
    assert "function updateAutoEyeBlinkRuntime(" in script
    assert "function applyAutoEyeBlinkToCoreModel(" in script
    assert "setParameterValueById('ParamEyeLOpen', openValue)" in script
    assert "setParameterValueById('ParamEyeROpen', openValue)" in script


def test_chat_script_applies_idle_breath_param_when_model_supports_it():
    script = _script_text()
    assert "breath: resolveParam('breath', 'ParamBreath')" in script
    assert "function applyIdleBreathParam(coreModel, idleOffsets = null)" in script
    assert "coreModel.setParameterValueById(support.breath, idleBreath + gestureBreath);" in script
    assert "applyIdleBreathParam(coreModel, patOffsetsApplied);" in script
    assert "applyIdleBreathParam(coreModel, trackingOffsets);" in script


def test_chat_script_blocks_fallback_eye_blink_when_eye_closing_state_is_active():
    script = _script_text()
    assert "function isEyeCloseExpressionActive(sample)" in script
    assert "function shouldSuspendAutoEyeBlink(sample, hasHeadPatEffect)" in script
    assert "sample.fromWeight > 0.001 && resolveExpressionEmotion(sample.fromExpression.emotion) === 'eyeclose';" in script
    assert "return sample.toWeight > 0.001 && resolveExpressionEmotion(sample.toExpression.emotion) === 'eyeclose';" in script


def test_chat_script_allows_expression_transition_duration_override():
    script = _script_text()
    assert "async function changeExpression(emotion, options = {})" in script
    assert "const durationMs = Number.isFinite(options.durationMs)" in script


def test_chat_script_uses_head_pat_fade_durations_for_expression_transitions():
    script = _script_text()
    assert "changeExpression(activeEmotion, { durationMs: headPatFadeInMs })" in script
    assert "changeExpression(endEmotion, { durationMs: headPatFadeOutMs })" in script


def test_chat_script_applies_expression_layers_inside_model_update_cycle():
    script = _script_text()
    assert "function applyExpressionLayer(coreModel, expression, weight)" in script
    assert "coreModel.addParameterValueById(param.id, param.value, weight);" in script
    assert "coreModel.multiplyParameterValueById(param.id, param.value, weight);" in script
    assert "coreModel.setParameterValueById(param.id, param.value, weight);" in script
    assert "function attachExpressionUpdateHook(model)" in script
    assert "internalModel.on('beforeModelUpdate', expressionRuntimeState.updateHook);" in script


def test_chat_script_loads_expression_definitions_with_blend_modes():
    script = _script_text()
    assert "const expressionRuntimeState = {" in script
    assert "definitionCache: new Map()," in script
    assert "function normalizeExpressionBlend(blend)" in script
    assert "blend: normalizeExpressionBlend(param.Blend)" in script
    assert "async function loadExpressionDefinition(emotion)" in script
    assert "const cached = expressionRuntimeState.definitionCache.get(expressionPath);" in script


def test_chat_script_overlaps_expression_fade_in_and_fade_out_weights():
    script = _script_text()
    assert "const fadeOutWeight = fromExpression ? (1 - Math.pow(progress, 3)) : 0;" in script
    assert "const fadeInWeight = 1 - Math.pow(1 - progress, 3);" in script
    assert "fromWeight: fadeOutWeight," in script
    assert "toWeight: fadeInWeight," in script


def test_chat_script_keeps_head_pat_eye_override_during_release_fade():
    script = _script_text()
    assert "function shouldUseHeadPatEyeCloseOverride()" in script
    assert "return resolveExpressionEmotion(headPatActiveEmotion) !== 'eyeclose';" in script
    assert "function shouldApplyHeadPatEyeOverrideNow(hasHeadPatEffect)" in script
    assert "return hasHeadPatEffect && shouldUseHeadPatEyeCloseOverride();" in script
    assert "const hasHeadPatBlend = headPatEnabled && patBlend > 0.001;" in script
    assert "const shouldApplyHeadPatEyeOverride = shouldApplyHeadPatEyeOverrideNow(hasHeadPatBlend);" in script


def test_chat_script_extracts_expression_transition_duration_and_state_helpers():
    script = _script_text()
    assert "function createEmptyExpressionTransition()" in script
    assert "function resolveExpressionTransitionDuration(resolvedEmotion, requestedDurationMs)" in script
    assert "function setExpressionTransition(nextExpression, durationMs)" in script
    assert "expressionRuntimeState.transition = {" in script


def test_chat_script_applies_head_pat_eye_override_with_fading_blend():
    script = _script_text()
    assert "if (shouldApplyHeadPatEyeOverride) {" in script
    assert "applyHeadPatEyeCloseOverride(coreModel, patBlend);" in script


def test_script_exposes_apply_mouth_pose_hook():
    script = _script_text()
    assert "function applyMouthPose(" in script
    assert "window.pyBridge.mouth_pose_update" in script


def test_script_guards_missing_model_parameters_for_mouth_pose():
    script = _script_text()
    assert "function setModelParameterValue(" in script
    assert "ParamMouthOpenY" in script
    assert "ParamJawOpen" in script
    assert "ParamMouthForm" in script
    assert "ParamMouthFunnel" in script
    assert "ParamMouthPuckerWiden" in script


def _run_mouth_expression_case(case):
    run_character(r"""
const character = context.createCharacter({...host, kind: 'pc'}, canvas);
const expression = {ParamMouthOpenY: 0.8, ParamJawOpen: 0.6, ParamMouthForm: 0.6,
    ParamMouthFunnel: 0.4, ParamMouthPuckerWiden: -0.5, ParamTongue: 0.1, ParamAccent: 0.7};
const parameters = Object.entries(expression).map(([Id, Value]) => ({Id, Value, Blend: 'Overwrite'}));
context.fetch = async () => ({ok: true, json: async () => ({Parameters: parameters})});
await context.applyENEModelSettings({modelPath: host.assetUrl('model', snapshot.entry_asset_id),
    availableEmotions: ['normal', 'bright']});
await context.changeExpression('bright', {durationMs: 0});
const render = () => listeners.get('model:beforeModelUpdate')();
render();
""" + case + "\ncharacter.dispose();")


def test_expression_holds_the_spoken_mouth_shape_then_gradually_restores_it():
    _run_mouth_expression_case(r"""
const form = () => values.get('ParamMouthForm');
const resting = form();
context.applyMouthPose({source: 'viseme', form: -0.8, tongue: 0.6});
const speaking = form();
assert.ok(speaking < resting);
now += 50;
values.delete('ParamAccent');
render();
assert.equal(form(), speaking);
assert.equal(values.get('ParamAccent'), expression.ParamAccent);

now += 60;
render();
now += 80;
render();
assert.ok(speaking < form() && form() < resting);
assert.ok(expression.ParamTongue < values.get('ParamTongue') && values.get('ParamTongue') < 0.6);
now += 300;
render();
assert.equal(form(), resting);
assert.equal(values.get('ParamTongue'), expression.ParamTongue);
""")


def test_chat_script_uses_rms_only_legacy_path_when_pose_source_is_rms():
    script = _script_text()
    assert "const poseSource = normalizeMouthPoseSource(pose.source);" in script
    assert "if (poseSource === MOUTH_POSE_SOURCE_RMS)" in script
    assert "setMouthOpen(open);" in script
    assert "clearMouthShapeParameters();" in script
    assert "setModelParameterValue('ParamJawOpen', 0);" in script
    assert "setModelParameterValue('ParamMouthForm', 0);" in script
    assert "setModelParameterValue('ParamMouthFunnel', 0);" in script
    assert "setModelParameterValue('ParamMouthPuckerWiden', 0);" in script
    assert "setModelParameterValue('ParamTongue', 0);" in script
    assert "return;" in script


def test_viseme_blends_expression_and_rms_clears_articulation():
    _run_mouth_expression_case(r"""
const pose = {source: 'viseme', open: 0.05, jaw: 0.05, form: -0.6,
    funnel: -0.5, pucker_widen: 0.3, tongue: 0.7};
const channels = ['ParamMouthOpenY', 'ParamJawOpen', 'ParamMouthForm',
    'ParamMouthFunnel', 'ParamMouthPuckerWiden', 'ParamTongue'];
const read = () => channels.map(id => values.get(id));
context.applyMouthPose(pose);
const blended = read();
await context.changeExpression('normal', {durationMs: 0});
render();
context.applyMouthPose(pose);
const neutral = read();
for (const index of [0, 1, 2, 3]) {
    assert.ok(neutral[index] < blended[index] && blended[index] < expression[channels[index]]);
}
assert.ok(expression.ParamMouthPuckerWiden < blended[4] && blended[4] < neutral[4]);
assert.equal(blended[5], pose.tongue);
assert.equal(neutral[5], pose.tongue);

await context.changeExpression('bright', {durationMs: 0});
render();
context.applyMouthPose({...pose, source: 'rms'});
assert.deepEqual(read(), [pose.open, 0, 0, 0, 0, 0]);
""")

from pathlib import Path
import json
import subprocess

from tests.chat_dom import run_dom_case, run_live2d_parameter_case
from tests.test_companion_character_runtime import run_character


WEB_DIR = Path(__file__).resolve().parents[1] / "assets" / "web"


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
window.setSyntheticGestureOffsets({bodyY: 2, bodyZ: -4, angleZ: 1});
applyTrackingParams(coreModel, 0, 0, {bodyY: 1, bodyZ: 2, angleZ: 1});
result.body = [calls.ParamBodyAngleY, calls.ParamBodyAngleZ, calls.ParamAngleZ];
"""
    )

    assert result["body"] == [3, -2, 2]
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
async function excursion(gesture, channel) {
    assert.equal(context.playSyntheticGesture(gesture), true);
    const samples = [];
    for (let frame = 0; frame < 40; frame++) {
        await tick();
        samples.push(values.get(channel));
    }
    context.stopSyntheticGesture();
    await advance(2);
    return [Math.min(...samples), Math.max(...samples)];
}
for (const [gesture, channel] of [['idle-look-around', 'ParamAngleX'], ['idle-tiny-nod', 'ParamAngleY']]) {
    const [low, high] = await excursion(gesture, channel);
    assert.ok(low < -1 && high > 1);
}
assert.ok((await excursion('idle-cute-tilt', 'ParamAngleZ'))[0] < -1);
const [down, up] = await excursion('idle-settle', 'ParamBodyAngleY');
assert.ok(-1 <= down && down < 0 && 0 < up && up <= 1);
character.dispose();
""")


def test_idle_toggle_restores_model_motion_and_independent_blink_settings():
    run_character(r"""
const character = context.createCharacter({...host, kind:'pc', currentModel:() => snapshot.model_version}, canvas);
const rig = model(), internal = rig.internalModel, playback = [];
const breath = {}, physics = {}, blink = {};
Object.assign(internal, {breath, physics, eyeBlink:blink,
    motionManager:{groups:{idle:'Rest'}, stopAllMotions:() => playback.push('stop')}});
rig.motion = () => playback.push('play');
context.PIXI.live2d.Live2DModel.from = async () => rig;
context.setBuiltinIdleMotionEnabled(false);
await context.applyENEModelSettings({modelPath:host.assetUrl('model', snapshot.entry_asset_id)});
assert.ok(!playback.includes('play'));
assert.notEqual(internal.motionManager.groups.idle, 'Rest');
assert.equal(internal.breath, null);
assert.equal(internal.physics, null);
context.setBuiltinIdleMotionEnabled(true);
assert.equal(playback.at(-1), 'play');
assert.equal(internal.motionManager.groups.idle, 'Rest');
assert.equal(internal.breath, breath);
assert.equal(internal.physics, physics);
context.setAutoEyeBlinkEnabled(false);
assert.equal(internal.eyeBlink, null);
assert.equal(internal.physics, physics);
context.setAutoEyeBlinkEnabled(true);
assert.equal(internal.eyeBlink, blink);
const transitions = playback.length;
const pointer = {pointerId:1, pointerType:'mouse', button:0, clientX:200, clientY:120, target:canvas, preventDefault() {}};
listeners.get('canvas:pointerdown')(pointer);
assert.equal(internal.eyeBlink, null);
assert.equal(playback.length, transitions);
listeners.get('window:pointerup')(pointer);
context.setBuiltinIdleMotionEnabled(false);
assert.equal(playback.at(-1), 'stop');
const samples = [];
for (let i = 0; i < 80; i++) {
    await tick();
    samples.push(values.get('ParamBreath'));
}
assert.ok(Math.max(...samples) > Math.min(...samples));
character.dispose();
""")


def test_model_renders_overlapping_expression_blends_and_reuses_returning_emotion():
    run_character(r"""
const character = context.createCharacter({...host, kind:'pc'}, canvas);
const definitions = {
    bright: [{Id:'SampleA', Value:4, Blend:'Add'}, {Id:'SampleB', Value:3, Blend:'Multiply'}],
    calm: [{Id:'SampleC', Value:5, Blend:'Overwrite'}],
};
const requests = [];
context.fetch = async url => {
    const emotion = url.split('/').pop();
    requests.push(emotion);
    return {ok:true, json:async () => ({Parameters:definitions[emotion]})};
};
await context.applyENEModelSettings({modelPath:host.assetUrl('model', snapshot.entry_asset_id),
    availableEmotions:['normal', 'bright', 'calm']});
const core = context.live2dModel.internalModel.coreModel;
core.addParameterValueById = (key, amount, weight) => values.set(key, values.get(key) + amount * weight);
core.multiplyParameterValueById = (key, factor, weight) => values.set(key, values.get(key) * (1 + (factor - 1) * weight));
core.setParameterValueById = (key, value, weight = 1) => values.set(key, (values.get(key) || 0) * (1 - weight) + value * weight);
function render() {
    const keys = ['SampleA', 'SampleB', 'SampleC'];
    for (const key of keys) values.set(key, 1);
    listeners.get('model:beforeModelUpdate')();
    return keys.map(key => values.get(key));
}
await context.changeExpression('bright', {durationMs:0});
assert.deepEqual(render(), [5,3,1]);
await context.changeExpression('calm', {durationMs:400});
now += 200;
const [a, b, c] = render();
assert.ok(1 < a && a < 5 && 1 < b && b < 3 && 1 < c && c < 5);
now += 200;
assert.deepEqual(render(), [1,1,5]);
await context.changeExpression('bright', {durationMs:0});
assert.deepEqual(render(), [5,3,1]);
assert.deepEqual(requests, ['bright', 'calm']);
character.dispose();
""")


def test_model_blinks_between_expressions_and_reopens_gradually_after_a_pat():
    run_character(r"""
const character = context.createCharacter({...host, kind:'pc', currentModel:() => snapshot.model_version}, canvas);
context.fetch = async () => ({ok:true, json:async () => ({Parameters: [
    {Id:'ParamEyeLOpen', Value:0.3, Blend:'Overwrite'}, {Id:'ParamEyeROpen', Value:0.3, Blend:'Overwrite'},
]})});
await context.applyENEModelSettings({modelPath:host.assetUrl('model', snapshot.entry_asset_id),
    availableEmotions:['normal', 'eyeclose']});
const render = () => listeners.get('model:beforeModelUpdate')();
function eyeRange() {
    const samples = [];
    for (let i = 0; i < 400; i++) {
        now += 16;
        render();
        assert.equal(values.get('ParamEyeLOpen'), values.get('ParamEyeROpen'));
        samples.push(values.get('ParamEyeLOpen'));
    }
    return [Math.min(...samples), Math.max(...samples)];
}
assert.deepEqual(eyeRange(), [0,1]);
await context.changeExpression('eyeclose', {durationMs:0});
assert.deepEqual(eyeRange(), [0.3,0.3]);
await context.changeExpression('normal', {durationMs:400});
now += 100;
render();
assert.ok(0 < values.get('ParamEyeLOpen') && values.get('ParamEyeLOpen') < 1);
assert.deepEqual(eyeRange(), [0,1]);
context.setHeadPatConfig(true, 1, 100, 400, 'normal', 'normal', 1);
const pointer = {pointerId:1, pointerType:'mouse', button:0, clientX:200, clientY:120,
    target:canvas, preventDefault() {}};
listeners.get('canvas:pointerdown')(pointer);
for (let i = 0; i < 4; i++) {await tick(); render();}
assert.equal(values.get('ParamEyeLOpen'), 0);
listeners.get('window:pointerup')(pointer);
await tick();
render();
const opening = values.get('ParamEyeLOpen');
assert.ok(0 < opening && opening < 1);
for (let i = 0; i < 9; i++) {await tick(); render();}
assert.equal(values.get('ParamEyeLOpen'), 1);
context.setHeadPatEmotionConfig('eyeclose', 'normal', 1);
listeners.get('canvas:pointerdown')(pointer);
for (let i = 0; i < 6; i++) {await tick(); render();}
assert.equal(values.get('ParamEyeLOpen'), 0.3);
listeners.get('window:pointerup')(pointer);
character.dispose();
""")


def test_image_avatar_preview_emotion_fallback_and_speech_keep_each_image_placement():
    result = _run_image_avatar_runtime_case("""
const images = {
    normal: 'normal.png',
    smile: {path: 'smile.png', placement: {scale: 1.4, xPercent: 25, yPercent: 75}},
};
applyImageAvatarSettings({avatarMode: 'image', imageAvatarPreviewEmotion: 'smile', imageAvatar: {images}});
function displayed() {
    const sprite = app.stage.children[0];
    return [sprite.texture.path, sprite.x, sprite.y, sprite.scale.x];
}
const preview = displayed();
applyImageAvatarMouthValue(0.5);
const speaking = displayed();
applyImageAvatarMouthValue(0);
const resting = displayed();
changeImageAvatarEmotion('unknown');
result = {preview, speaking, resting, fallback: displayed()};
""")
    assert result["preview"] == result["resting"] == ["smile.png", 250, 600, 1.4]
    assert result["speaking"] == ["smile.png", 250, 595, 1.4]
    assert result["fallback"] == ["normal.png", 500, 400, 1]


def test_image_avatar_texture_failure_and_recovery_update_the_visible_stage():
    result = _run_image_avatar_runtime_case("""
const config = {avatarMode: 'image', imageAvatar: {images: {normal: 'sample.png'}}};
const states = [];
for (const recovery of ['same', 'replacement']) {
    const callbacks = [];
    let texture = {valid: false, baseTexture: {on(event, listener) {
        if (event === 'error') callbacks.push(listener);
    }}};
    PIXI.Texture.from = () => texture;
    const shown = () => app.stage.children.length === 1 && app.stage.children[0] instanceof PIXI.Sprite;
    const warning = () => app.stage.children.length === 1 && app.stage.children[0] instanceof PIXI.Text;
    applyImageAvatarSettings(config);
    changeImageAvatarEmotion('normal');
    const initial = shown();
    callbacks[0](new Error('합성 이미지 누락'));
    const failed = warning();
    applyImageAvatarSettings(config);
    const retry = warning();
    if (recovery === 'same') texture.valid = true;
    else texture = {valid: true, baseTexture: {}};
    applyImageAvatarSettings(config);
    states.push([initial, failed, retry, shown(), callbacks.length]);
}
result = states;
""")
    assert result == [[True, True, True, True, 1]] * 2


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


def test_live2d_parameter_runtime_merges_dirty_removes_and_skips_invalid_values():
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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
    result = run_live2d_parameter_case(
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


def test_failed_legacy_edit_and_reroll_unlock_the_chat_and_keep_previous_replies():
    result = run_dom_case("""
window.eneCompanionChat = null;
const makeElement = document.createElement;
document.createElement = tag => {
    const node = makeElement(tag);
    if (tag === 'textarea') node.setSelectionRange = () => {};
    return node;
};
const attempts = [];
function reject(label) {
    attempts.push([label, sendButton.disabled]);
    throw Error('합성 연결 끊김');
}
bridge.reroll_last_response = () => reject('reroll');
bridge.edit_last_user_message = value => reject(value);
addMessage('초안', 'user');
addMessage('첫 번째 응답', 'assistant');
await Promise.resolve();
const click = selector => chatMessages.querySelector(selector).click();
click('.message-reroll-btn');
const recovered = !sendButton.disabled;
click('.message-edit-btn');
chatMessages.querySelector('.inline-edit-input').value = '고친 도형';
click('.inline-edit-save');
bridge.message_received.emit('새 응답', 'normal', '');
await Promise.resolve();
result = {attempts, recovered, ready: !sendButton.disabled,
    replies:chatMessages.querySelectorAll('.assistant .message-bubble').map(node => node.textContent)};
""")
    assert result["attempts"] == [["reroll", True], ["고친 도형", True]]
    assert result["recovered"] and result["ready"]
    assert result["replies"][0] == "첫 번째 응답"
    assert result["replies"][-1] == "새 응답"


def test_typing_speed_applies_to_visible_text_and_accelerates_long_replies():
    result = run_dom_case("""
const scheduled = [];
window.setTimeout = (callback, delay) => { scheduled.push({callback, delay}); return scheduled.length; };
async function display(speed, length) {
    window.setTypingEffectConfig({enabled:true, speed});
    const text = '가'.repeat(length);
    const message = addMessage(text, 'assistant');
    const visibleText = () => message.querySelector('.message-bubble')?.textContent;
    await Promise.resolve();
    let elapsed = 0, partial = false;
    while (scheduled.length) {
        const next = scheduled.shift();
        elapsed += next.delay;
        next.callback();
        partial ||= visibleText()?.length > 0 && visibleText().length < length;
        await Promise.resolve();
    }
    if (visibleText() !== text || !partial) throw Error('타이핑 중간 또는 최종 본문 누락');
    return elapsed;
}
result = {fast:await display('fast', 20), slow:await display('slow', 20), long:await display('slow', 200)};
""")
    assert 0 < result["fast"] < result["slow"] < result["long"]
    assert result["long"] < 10 * result["slow"]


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
const core = context.live2dModel.internalModel.coreModel;
core.setParameterValueById = (id, value) => {
    if (id === 'ParamJawOpen') throw Error('합성 모델에 없는 채널');
    values.set(id, value);
};
context.applyMouthPose(pose);
assert.equal(values.get('ParamTongue'), pose.tongue);
""")

/**
 * The 3D Director Desk document — opentv's `Stage3DState`, ported verbatim,
 * plus the motion Calliope keeps from its earlier builder.
 *
 * The camelCase keys ARE the server's wire format (`calliope.stage.models`,
 * stored as `shot_composition.scene_json`), so this document round-trips
 * without translation.
 *
 * Calliope differences from opentv (each marked "Calliope"):
 * - Paths are ABSOLUTE under the assets dir (served by `/api/file`), where
 *   opentv keeps project-relative paths: `glbPath`, `backdropImagePath`,
 *   `snapshots[].assetPath`, `lastCapturePath`.
 * - `motion`: actor keyframe tracks + a camera track + playback (opentv's desk
 *   has no timeline — only an eased A→B camera glide).
 * - `version`, `showThirds`, `gates` (Brief/Cut approvals).
 *
 * Ported from nexu-io/opentv `shared/types.ts` (Apache-2.0).
 */

export type StageAspectRatio = '16:9' | '9:16' | '1:1' | '2.39:1';

/** A saved camera pose ("pin"). `focalLengthMm` wins over `fov` when both are set. */
export interface Stage3DCameraPin {
	id: string;
	label: string;
	position: [number, number, number];
	target: [number, number, number];
	fov?: number;
	aspectRatio?: StageAspectRatio;
	focalLengthMm?: number;
	/** A `SHOT_PRESETS` id (sceneBuilder.ts). */
	shotPreset?: string;
	/** Calliope: the canvas image-artifact node created from this pin's last capture. */
	linkedNodeId?: number;
	lastCaptureUrl?: string;
	/** Calliope: absolute path of the last capture taken from this pin. */
	lastCapturePath?: string;
}

export type Stage3DPosePreset =
	| 'idle'
	| 'walk'
	| 'run'
	| 'sit'
	| 'dialogue'
	| 'action'
	| 'crouch'
	| 'point';

/** Nine joint overrides in radians on top of the pose preset. */
export interface Stage3DPoseJoints {
	headYaw?: number;
	headPitch?: number;
	torsoLean?: number;
	leftArmRaise?: number;
	rightArmRaise?: number;
	leftElbow?: number;
	rightElbow?: number;
	leftLegSwing?: number;
	rightLegSwing?: number;
}

export interface Stage3DActor {
	id: string;
	label: string;
	/** Marker color (a swatch from `ACTOR_SWATCH_COLORS`). */
	color: string;
	position: [number, number, number];
	rotationY?: number;
	height?: number;
	rotation?: [number, number, number];
	scale?: [number, number, number];
	uniformScale?: number;
	visible?: boolean;
	posePreset?: Stage3DPosePreset;
	poseJoints?: Stage3DPoseJoints;
}

export type Stage3DPropKind =
	| 'box'
	| 'cylinder'
	| 'sphere'
	| 'wall'
	| 'floor'
	| 'desk'
	| 'chair'
	| 'pillar'
	| 'stairs'
	| 'arch'
	| 'glb';

export interface Stage3DProp {
	id: string;
	label: string;
	kind: Stage3DPropKind;
	/** Calliope: absolute path of an imported .glb / .gltf / .obj set or prop. */
	glbPath?: string;
	position: [number, number, number];
	/** Euler XYZ in radians (the three.js unit — the inspector formats degrees). */
	rotation: [number, number, number];
	scale: [number, number, number];
	color: string;
	visible?: boolean;
}

export interface Stage3DSnapshot {
	id: string;
	cameraId: string;
	label: string;
	/** Calliope: absolute path of the captured PNG. */
	assetPath: string;
	createdAt: string;
}

export type StageLightingPreset = 'studio' | 'cyber' | 'golden';

export interface Stage3DState {
	/** Calliope: absolute path of a whole-set GLB (opentv's `glbRelativePath`). */
	glbPath?: string;
	presetId?: string;
	lightingPreset?: StageLightingPreset;
	showGrid?: boolean;
	activeCameraId?: string;
	/** The two ends of the A→B camera move. */
	startCameraId?: string;
	endCameraId?: string;
	cameras: Stage3DCameraPin[];
	actors: Stage3DActor[];
	props?: Stage3DProp[];
	/** Calliope: absolute path of a 360° equirectangular backdrop. */
	backdropImagePath?: string;
	/** The last prompt the deterministic scene builder consumed. */
	scenePrompt?: string;
	/** Degrees, 0–360. */
	keyLightAngle?: number;
	ambientIntensity?: number;
	snapshots?: Stage3DSnapshot[];
}

// ── Calliope motion (carried over from the earlier Build Scene) ─────────────

/** One pose pinned on an actor's track at `time` seconds. */
export interface StageKeyframe {
	id: string;
	time: number;
	position: [number, number, number];
	rotationY: number;
	uniformScale?: number;
	joints?: Stage3DPoseJoints;
}

/** One camera pose pinned on the camera track at `time` seconds. */
export interface StageCameraKeyframe {
	id: string;
	time: number;
	position: [number, number, number];
	target: [number, number, number];
	focalLengthMm?: number;
}

export interface StageMotion {
	/** Length of the blockout in seconds (1–60). */
	durationSec: number;
	/** Per actor id, sorted by time. */
	actorTracks: Record<string, StageKeyframe[]>;
	cameraTrack: StageCameraKeyframe[];
}

/** Brief/Cut human approvals. */
export interface StageGate {
	approved_at: string;
	source?: string;
	note?: string | null;
}

export interface StageDocument extends Stage3DState {
	version: 2;
	showThirds?: boolean;
	motion?: StageMotion;
	gates?: { brief?: StageGate | null; cut?: StageGate | null };
}

export const STAGE_VERSION = 2 as const;

/** Hard cap of a blockout's timeline — exported videos stay under a minute. */
export const MAX_STAGE_DURATION_SEC = 60;

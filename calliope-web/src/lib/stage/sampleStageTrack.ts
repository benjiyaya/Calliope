/**
 * Samples the Director Desk's motion tracks at a time.
 *
 * Adapted from Calliope's earlier `shot/motion/sampleTrack.ts` (a port of
 * open-media's AnimatedObject, MIT), re-pointed at the stage keyframes: an
 * actor track interpolates position, facing, scale and the nine joints; the
 * camera track interpolates position, look-at and focal length. Ease is the
 * same cosine (smoothstep) curve, so a held pose eases in and out of each
 * keyframe. Framework-free.
 */
import { focalLengthToFov } from './sceneBuilder';
import type { Stage3DPoseJoints, StageCameraKeyframe, StageKeyframe } from './types';

type Vec3 = [number, number, number];

export interface SampledActorPose {
	position: Vec3;
	rotationY: number;
	uniformScale: number;
	joints: Stage3DPoseJoints;
}

export interface SampledCameraPose {
	position: Vec3;
	target: Vec3;
	focalLengthMm?: number;
	/** Degrees, derived from the focal length (a 24 mm sensor height). */
	fov?: number;
}

function lerp(a: number, b: number, k: number): number {
	return a + (b - a) * k;
}

function lerpVec3(a: Vec3, b: Vec3, k: number): Vec3 {
	return [lerp(a[0], b[0], k), lerp(a[1], b[1], k), lerp(a[2], b[2], k)];
}

/** The facing angle takes the short way round (radians). */
function lerpAngle(a: number, b: number, k: number): number {
	const twoPi = Math.PI * 2;
	let delta = (b - a) % twoPi;
	if (delta > Math.PI) delta -= twoPi;
	if (delta < -Math.PI) delta += twoPi;
	return a + delta * k;
}

function lerpJoints(a: Stage3DPoseJoints | undefined, b: Stage3DPoseJoints | undefined, k: number): Stage3DPoseJoints {
	if (!a && !b) return {};
	const keys = new Set<keyof Stage3DPoseJoints>([...Object.keys(a ?? {}), ...Object.keys(b ?? {})] as (keyof Stage3DPoseJoints)[]);
	const out: Stage3DPoseJoints = {};
	for (const key of keys) {
		out[key] = lerp(a?.[key] ?? 0, b?.[key] ?? 0, k);
	}
	return out;
}

/** The two keyframes around `time` and the eased fraction between them. */
function bracket<T extends { time: number }>(track: T[], time: number): { a: T; b: T; k: number } {
	const sorted = track.length > 1 ? [...track].sort((x, y) => x.time - y.time) : track;
	if (sorted.length === 1 || time <= sorted[0].time) return { a: sorted[0], b: sorted[0], k: 0 };
	const last = sorted[sorted.length - 1];
	if (time >= last.time) return { a: last, b: last, k: 0 };
	let a = sorted[0];
	let b = last;
	for (let i = 0; i < sorted.length - 1; i++) {
		if (time >= sorted[i].time && time <= sorted[i + 1].time) {
			a = sorted[i];
			b = sorted[i + 1];
			break;
		}
	}
	const span = b.time - a.time;
	return { a, b, k: span > 0 ? 0.5 - 0.5 * Math.cos((Math.PI * (time - a.time)) / span) : 0 };
}

/** An actor's pose on its track at `time`; null for an empty track (the caller
 * then renders the actor's live fields). */
export function sampleActorTrack(track: StageKeyframe[] | undefined, time: number): SampledActorPose | null {
	if (!track || track.length === 0) return null;
	const { a, b, k } = bracket(track, time);
	return {
		position: lerpVec3(a.position, b.position, k),
		rotationY: lerpAngle(a.rotationY, b.rotationY, k),
		uniformScale: lerp(a.uniformScale ?? 1, b.uniformScale ?? 1, k),
		joints: lerpJoints(a.joints, b.joints, k),
	};
}

/** The camera on its track at `time`; null for an empty track. */
export function sampleCameraTrack(track: StageCameraKeyframe[] | undefined, time: number): SampledCameraPose | null {
	if (!track || track.length === 0) return null;
	const { a, b, k } = bracket(track, time);
	const hasFocal = a.focalLengthMm !== undefined || b.focalLengthMm !== undefined;
	const focalLengthMm = hasFocal ? lerp(a.focalLengthMm ?? b.focalLengthMm!, b.focalLengthMm ?? a.focalLengthMm!, k) : undefined;
	return {
		position: lerpVec3(a.position, b.position, k),
		target: lerpVec3(a.target, b.target, k),
		focalLengthMm,
		fov: focalLengthMm !== undefined ? focalLengthToFov(focalLengthMm) : undefined,
	};
}

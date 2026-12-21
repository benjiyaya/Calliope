/**
 * Timeline core: clip/track math for the video editor — framework-free and
 * unit-tested standalone (`scripts/check-editor-timeline.mjs`).
 *
 * Ported from nexu-io/opentv
 * `web/src/components/workbenches/videoeditor/timelineUtils.ts` (Apache-2.0).
 * Calliope changes are marked "Calliope:". The canvas-node builders
 * (`sortNodesLeftToRight`, `buildInitialTimelineFromCanvas`,
 * `importSubtitlesFromCanvas`) are not ported: Calliope seeds the timeline on
 * the server from the project's clips (`calliope.timeline.seed`).
 */
import type {
	EditorAspectRatio,
	EditorFilterPreset,
	EditorSubtitleItem,
	EditorTimelineClip,
	EditorTimelineState,
	EditorTrackKind,
	EditorTransitionType,
	SubtitleMode,
	SubtitleStyleKind,
} from './types';

export type MediaTarget = 'video' | 'audio-vo' | 'audio-bgm';

export function matchesMediaTarget(
	kind: 'image' | 'video' | 'audio',
	target: MediaTarget | null,
): boolean {
	if (!target) return kind === 'image' || kind === 'video' || kind === 'audio';
	return target === 'video' ? kind === 'image' || kind === 'video' : kind === 'audio';
}

export function resolveMediaTrack(
	asset: { kind: string; role?: string },
	target: MediaTarget | null,
	hint?: EditorTrackKind,
): EditorTrackKind {
	if (asset.kind !== 'audio') return 'video';
	if (target === 'audio-vo') return target;
	if (hint === 'audio-sfx' || asset.role === 'sfx') return 'audio-sfx';
	if (target === 'audio-bgm' || hint === 'audio-bgm' || asset.role === 'bgm') return 'audio-bgm';
	return 'audio-vo';
}

export interface ActiveVideoFrameState {
	activeClip: EditorTimelineClip | null;
	outgoingClip: EditorTimelineClip | null;
	transitionType: EditorTransitionType;
	transitionProgress: number;
}

export interface ActiveClipsSnapshot {
	video: ActiveVideoFrameState;
	audioClips: EditorTimelineClip[];
	subtitles: EditorSubtitleItem[];
}

export const DEFAULT_IMAGE_DURATION_SEC = 3;
export const DEFAULT_VIDEO_DURATION_SEC = 5;
export const DEFAULT_AUDIO_DURATION_SEC = 4;
export const MIN_TIMELINE_DURATION_SEC = 5;
export const MIN_CLIP_DURATION_SEC = 0.2;
export const MIN_TIMELINE_PX_PER_SEC = 6;
export const MAX_TIMELINE_PX_PER_SEC = 600;
export const DEFAULT_TIMELINE_PX_PER_SEC = 72;

const VALID_TRANSITIONS = new Set<EditorTransitionType>([
	'none',
	'fade',
	'dissolve',
	'wipeleft',
	'wiperight',
	'slideleft',
]);

export function roundSec(value: number): number {
	if (!Number.isFinite(value)) return 0;
	return Math.round(value * 1000) / 1000;
}

export function clampNum(value: number, min: number, max: number): number {
	if (!Number.isFinite(value)) return min;
	return Math.min(max, Math.max(min, value));
}

export function normalizeTimelineAspectRatio(
	aspectRatio?: string | null,
): EditorTimelineState['aspectRatio'] {
	if (
		aspectRatio === '16:9' ||
		aspectRatio === '9:16' ||
		aspectRatio === '1:1' ||
		aspectRatio === '4:3'
	) {
		return aspectRatio;
	}
	return '16:9';
}

/**
 * Calliope: which cues reach the export and how. Mirrors
 * `EditorTimelineState.subtitle_mode()` on the server exactly.
 */
export function subtitleMode(
	timeline: Pick<EditorTimelineState, 'subtitles' | 'burnSubtitles' | 'softSubtitles'>,
): SubtitleMode {
	if (!timeline.subtitles.some((sub) => sub.text.trim().length > 0)) return 'off';
	if (timeline.burnSubtitles === true) return 'burn';
	if (timeline.burnSubtitles === false) return timeline.softSubtitles === true ? 'soft' : 'off';
	return 'burn';
}

/** Calliope: set the cue destination: off (hidden), soft track, or burned. */
export function withSubtitleMode(
	timeline: EditorTimelineState,
	mode: SubtitleMode,
): EditorTimelineState {
	return {
		...timeline,
		burnSubtitles: mode === 'burn',
		softSubtitles: mode === 'soft',
	};
}

// A probe can finish after preview metadata or a manual edit. Only resize an
// untouched placeholder, even if the preview has already filled in its length.
export function applySourceDuration(
	clip: EditorTimelineClip,
	sourceDurationSec: number,
	initial: EditorTimelineClip = clip,
): EditorTimelineClip {
	const speed = clampNum(clip.speed ?? 1, 0.5, 2);
	const fallback = clip.kind === 'audio' ? DEFAULT_AUDIO_DURATION_SEC : DEFAULT_VIDEO_DURATION_SEC;
	// Calliope: a seeded project clip carries a planned (integer) duration, not
	// the 5 s placeholder — that estimate is still "untouched", so a clip with a
	// project origin counts as a placeholder whatever its planned length.
	const placeholder = initial.durationSec === fallback || initial.clipId !== undefined;
	// `== null` on purpose: a document saved by an older server may carry an
	// explicit null for an optional field — it must read as "unset".
	const untouched =
		(clip.trimStartSec ?? 0) === 0 &&
		(clip.trimEndSec == null ||
			Math.abs(clip.trimEndSec - clip.durationSec * speed) < 0.05) &&
		placeholder &&
		(clip.sourceDurationSec == null
			? clip.durationSec === initial.durationSec
			: clip.trimEndSec === clip.sourceDurationSec);
	if (!untouched) return { ...clip, sourceDurationSec };
	return {
		...clip,
		sourceDurationSec,
		trimEndSec: sourceDurationSec,
		durationSec: roundSec(Math.max(MIN_CLIP_DURATION_SEC, sourceDurationSec / speed)),
	};
}

// Keep this bookkeeping local to the open editor. A duration can change twice
// (preview metadata, then probe), and edits may return to the exact default.
export function createDurationReconciler(initial: EditorTimelineClip[]) {
	const originals = new Map(initial.map((c) => [c.id, c]));
	const trimmed = new Set<string>();
	const follows = new Map<string, string>();
	const last = new Map<EditorTrackKind, EditorTimelineClip>();
	for (const clip of [...initial].sort((a, b) => a.startSec - b.startSec)) {
		const previous = last.get(clip.track);
		// Calliope: opentv also requires a shared canvas source node here; the
		// server seed has none, and its whole chain is one automatic run, so
		// contiguity on the same track is the link.
		if (previous && roundSec(previous.startSec + previous.durationSec) === clip.startSec) {
			follows.set(clip.id, previous.id);
		}
		last.set(clip.track, clip);
	}

	function recordEdits(before: EditorTimelineClip[], after: EditorTimelineClip[]) {
		if (before === after) return;
		const beforeById = new Map(before.map((c) => [c.id, c]));
		for (const clip of after) {
			const old = beforeById.get(clip.id);
			if (!old) continue;
			if (old.startSec !== clip.startSec || old.track !== clip.track) follows.delete(clip.id);
			if (
				old.durationSec !== clip.durationSec ||
				old.trimStartSec !== clip.trimStartSec ||
				old.trimEndSec !== clip.trimEndSec ||
				old.speed !== clip.speed
			)
				trimmed.add(clip.id);
		}
	}

	function reconcile(
		clips: EditorTimelineClip[],
		durationFor: (clip: EditorTimelineClip) => number | undefined,
	) {
		const byId = new Map(clips.map((clip, index) => [clip.id, index]));
		const updated = clips.map((clip) => {
			const sourceDurationSec = durationFor(clip);
			if (!sourceDurationSec) return clip;
			if (trimmed.has(clip.id)) return { ...clip, sourceDurationSec };
			return applySourceDuration(clip, sourceDurationSec, originals.get(clip.id));
		});
		// Walk original links in time order so a correction propagates down a
		// contiguous run, stopping at gaps, overlaps and manually positioned clips.
		for (const [id, previousId] of follows) {
			const i = byId.get(id);
			const prev = byId.get(previousId);
			if (
				i === undefined ||
				prev === undefined ||
				clips[i].track !== clips[prev].track ||
				clips[i].startSec !== roundSec(clips[prev].startSec + clips[prev].durationSec)
			)
				continue;
			const startSec = roundSec(updated[prev].startSec + updated[prev].durationSec);
			if (startSec !== clips[i].startSec) updated[i] = { ...updated[i], startSec };
		}
		return updated;
	}

	return { recordEdits, reconcile };
}

export function computeTimelineDuration(
	timeline: Pick<EditorTimelineState, 'clips' | 'subtitles'>,
): number {
	let maxEnd = MIN_TIMELINE_DURATION_SEC;
	for (const clip of timeline.clips) {
		const end = clip.startSec + clip.durationSec;
		if (Number.isFinite(end) && end > maxEnd) {
			maxEnd = end;
		}
	}
	for (const sub of timeline.subtitles) {
		if (Number.isFinite(sub.endSec) && sub.endSec > maxEnd) {
			maxEnd = sub.endSec;
		}
	}
	return roundSec(maxEnd);
}

export function splitClipAtTime(
	clips: EditorTimelineClip[],
	clipId: string,
	splitSec: number,
): EditorTimelineClip[] {
	const index = clips.findIndex((c) => c.id === clipId);
	if (index === -1) return clips;

	const target = clips[index];
	const minHalf = 0.1;
	if (
		!Number.isFinite(splitSec) ||
		splitSec <= target.startSec + minHalf ||
		splitSec >= target.startSec + target.durationSec - minHalf
	) {
		return clips;
	}

	const speed = clampNum(target.speed ?? 1, 0.5, 2.0);
	const leftDuration = roundSec(splitSec - target.startSec);
	const rightDuration = roundSec(target.durationSec - leftDuration);
	const baseTrimStart = Math.max(0, target.trimStartSec ?? 0);
	const splitSourcePoint = roundSec(baseTrimStart + leftDuration * speed);
	const originalTrimEnd =
		target.trimEndSec !== undefined
			? target.trimEndSec
			: roundSec(baseTrimStart + target.durationSec * speed);

	const leftClip: EditorTimelineClip = {
		...target,
		durationSec: leftDuration,
		trimStartSec: baseTrimStart,
		trimEndSec: splitSourcePoint,
	};

	const rightClip: EditorTimelineClip = {
		...target,
		id: `${target.id}-s${Math.round(splitSec * 100)}`,
		startSec: roundSec(splitSec),
		durationSec: rightDuration,
		trimStartSec: splitSourcePoint,
		trimEndSec: Math.max(splitSourcePoint + minHalf * speed, originalTrimEnd),
		transitionIn: 'none',
		// Calliope: the right half is a new edit — it no longer stands for the project clip.
		clipId: undefined,
	};

	return [...clips.slice(0, index), leftClip, rightClip, ...clips.slice(index + 1)];
}

export function rippleCompactVideoTrack(clips: EditorTimelineClip[]): EditorTimelineClip[] {
	const videoWithIndex = clips
		.map((clip, idx) => ({ clip, idx }))
		.filter((item) => item.clip.track === 'video')
		.sort((a, b) => a.clip.startSec - b.clip.startSec || a.idx - b.idx);

	const compactedMap = new Map<string, EditorTimelineClip>();
	let cursor = 0;
	for (const { clip } of videoWithIndex) {
		const dur = Math.max(MIN_CLIP_DURATION_SEC, clip.durationSec);
		compactedMap.set(clip.id, {
			...clip,
			startSec: roundSec(cursor),
		});
		cursor = roundSec(cursor + dur);
	}

	return clips.map((clip) => compactedMap.get(clip.id) ?? clip);
}

type SubtitleState = Pick<EditorTimelineState, 'subtitles' | 'burnSubtitles' | 'softSubtitles'>;

function visibleSubtitles(timeline: SubtitleState): EditorSubtitleItem[] {
	// Calliope: cues that ship as a soft track stay visible in the preview too
	// (opentv hides them whenever burnSubtitles is false, because "off" there
	// means dropped from the export entirely).
	if (timeline.burnSubtitles === false && timeline.softSubtitles !== true) return [];
	return timeline.subtitles.filter((sub) => sub.text.trim().length > 0);
}

export { visibleSubtitles };

/**
 * The export projection. Calliope renders the SAVED document on the server
 * (clips play in startSec order, gaps become black), so the editor does not
 * need to rewrite the cut before exporting — this stays for parity and tests.
 */
export function buildExportTimeline(timeline: EditorTimelineState): EditorTimelineState {
	const subtitles = visibleSubtitles(timeline);
	return {
		...timeline,
		clips: rippleCompactVideoTrack(timeline.clips),
		subtitles,
		// Avoid falling back to script subtitles when all editor cues are blank.
		// Calliope: never flips a soft-track cut to burned.
		burnSubtitles: subtitles.length > 0 ? timeline.burnSubtitles !== false : false,
	};
}

export function findActiveClipsAtTime(
	timeline: Pick<EditorTimelineState, 'clips'> & SubtitleState,
	t: number,
): ActiveClipsSnapshot {
	const safeT = Number.isFinite(t) ? Math.max(0, t) : 0;
	const videoClips = timeline.clips
		.filter((c) => c.track === 'video')
		.sort((a, b) => a.startSec - b.startSec);

	let activeIdx = -1;
	for (let i = 0; i < videoClips.length; i++) {
		const c = videoClips[i];
		if (safeT >= c.startSec && safeT < c.startSec + c.durationSec) {
			activeIdx = i;
		}
	}

	let videoState: ActiveVideoFrameState = {
		activeClip: null,
		outgoingClip: null,
		transitionType: 'none',
		transitionProgress: 0,
	};

	if (activeIdx >= 0) {
		const activeClip = videoClips[activeIdx];
		const prevClip = activeIdx > 0 ? videoClips[activeIdx - 1] : null;
		const rawTrans = activeClip.transitionIn ?? 'none';
		const hasTransition =
			prevClip !== null && rawTrans !== 'none' && VALID_TRANSITIONS.has(rawTrans);

		if (hasTransition && prevClip) {
			const reqDur = activeClip.transitionDurationSec ?? 0.5;
			const transDur = Math.max(
				0.1,
				Math.min(reqDur, prevClip.durationSec * 0.45, activeClip.durationSec * 0.45),
			);
			const elapsed = safeT - activeClip.startSec;
			if (elapsed >= 0 && elapsed < transDur) {
				videoState = {
					activeClip,
					outgoingClip: prevClip,
					transitionType: rawTrans,
					transitionProgress: clampNum(elapsed / transDur, 0, 1),
				};
			} else {
				videoState = {
					activeClip,
					outgoingClip: null,
					transitionType: 'none',
					transitionProgress: 0,
				};
			}
		} else {
			videoState = {
				activeClip,
				outgoingClip: null,
				transitionType: 'none',
				transitionProgress: 0,
			};
		}
	}

	const audioClips = timeline.clips.filter(
		(c) =>
			c.track !== 'video' &&
			c.muted !== true &&
			safeT >= c.startSec &&
			safeT < c.startSec + c.durationSec,
	);

	const subtitles = visibleSubtitles(timeline).filter(
		(sub) => safeT >= sub.startSec && safeT < sub.endSec,
	);

	return {
		video: videoState,
		audioClips,
		subtitles,
	};
}

export function getPreviewCssFilter(
	clip: Partial<
		Pick<EditorTimelineClip, 'filterPreset' | 'brightness' | 'contrast' | 'saturation'>
	>,
): string {
	const parts: string[] = [];
	const preset: EditorFilterPreset = clip.filterPreset ?? 'none';

	switch (preset) {
		case 'noir':
			parts.push('grayscale(1)', 'contrast(1.15)');
			break;
		case 'cinema':
			parts.push('contrast(1.08)', 'saturate(0.92)');
			break;
		case 'warm':
			parts.push('sepia(0.18)', 'saturate(1.14)', 'brightness(1.02)');
			break;
		case 'cool':
			parts.push('contrast(1.04)', 'saturate(1.06)', 'hue-rotate(-12deg)');
			break;
		case 'vivid':
			parts.push('contrast(1.08)', 'saturate(1.28)');
			break;
		case 'none':
		default:
			break;
	}

	if (clip.brightness !== undefined && Number.isFinite(clip.brightness) && clip.brightness !== 0) {
		const cssBrightness = clampNum(1 + clip.brightness, 0.1, 2);
		parts.push(`brightness(${cssBrightness.toFixed(3)})`);
	}

	if (clip.contrast !== undefined && Number.isFinite(clip.contrast) && clip.contrast !== 1) {
		const cssContrast = clampNum(clip.contrast, 0.1, 3);
		parts.push(`contrast(${cssContrast.toFixed(3)})`);
	}

	if (clip.saturation !== undefined && Number.isFinite(clip.saturation) && clip.saturation !== 1) {
		const cssSaturation = clampNum(clip.saturation, 0, 3);
		parts.push(`saturate(${cssSaturation.toFixed(3)})`);
	}

	return parts.length > 0 ? parts.join(' ') : 'none';
}

export function formatTimecode(sec: number, fps = 24): string {
	const safe = Number.isFinite(sec) && sec > 0 ? sec : 0;
	const totalWholeSec = Math.floor(safe);
	const mins = Math.floor(totalWholeSec / 60);
	const secs = totalWholeSec % 60;
	const safeFps = Math.max(1, Math.round(fps));
	const frames = Math.min(safeFps - 1, Math.floor((safe - totalWholeSec) * safeFps));
	return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}.${String(frames).padStart(2, '0')}`;
}

export function pxPerSecToZoomSlider(pxPerSec: number): number {
	const clamped = clampNum(pxPerSec, MIN_TIMELINE_PX_PER_SEC, MAX_TIMELINE_PX_PER_SEC);
	const ratio =
		Math.log(clamped / MIN_TIMELINE_PX_PER_SEC) /
		Math.log(MAX_TIMELINE_PX_PER_SEC / MIN_TIMELINE_PX_PER_SEC);
	return Math.round(clampNum(ratio * 100, 0, 100));
}

export function zoomSliderToPxPerSec(sliderVal: number): number {
	const ratio = clampNum(sliderVal, 0, 100) / 100;
	const raw =
		MIN_TIMELINE_PX_PER_SEC * Math.pow(MAX_TIMELINE_PX_PER_SEC / MIN_TIMELINE_PX_PER_SEC, ratio);
	return clampNum(Math.round(raw * 10) / 10, MIN_TIMELINE_PX_PER_SEC, MAX_TIMELINE_PX_PER_SEC);
}

export function computeZoomedPxPerSec(currentPxPerSec: number, wheelDeltaY: number): number {
	const safeCurrent = clampNum(currentPxPerSec, MIN_TIMELINE_PX_PER_SEC, MAX_TIMELINE_PX_PER_SEC);
	if (!Number.isFinite(wheelDeltaY) || wheelDeltaY === 0) return safeCurrent;
	const factor = clampNum(Math.exp(-wheelDeltaY * 0.0025), 0.75, 1.35);
	return clampNum(
		Math.round(safeCurrent * factor * 10) / 10,
		MIN_TIMELINE_PX_PER_SEC,
		MAX_TIMELINE_PX_PER_SEC,
	);
}

export function computeActualContentEndSec(
	timeline: Pick<EditorTimelineState, 'clips' | 'subtitles'>,
): number {
	let maxEnd = 0;
	for (const clip of timeline.clips) {
		const end = clip.startSec + clip.durationSec;
		if (Number.isFinite(end) && end > maxEnd) {
			maxEnd = end;
		}
	}
	for (const sub of timeline.subtitles) {
		if (Number.isFinite(sub.endSec) && sub.endSec > maxEnd) {
			maxEnd = sub.endSec;
		}
	}
	return roundSec(maxEnd);
}

export function computeFitPxPerSec(contentSpanSec: number, viewportWidthPx: number): number {
	const safeSpan = Math.max(0.3, Number.isFinite(contentSpanSec) ? contentSpanSec : 0) * 1.15;
	const availWidth = Math.max(240, (Number.isFinite(viewportWidthPx) ? viewportWidthPx : 720) - 48);
	return clampNum(
		Math.round((availWidth / safeSpan) * 10) / 10,
		MIN_TIMELINE_PX_PER_SEC,
		MAX_TIMELINE_PX_PER_SEC,
	);
}

const RULER_TICK_CANDIDATES: ReadonlyArray<{
	majorSec: number;
	minorDivisions: number;
}> = [
	{ majorSec: 0.1, minorDivisions: 2 },
	{ majorSec: 0.2, minorDivisions: 2 },
	{ majorSec: 0.5, minorDivisions: 5 },
	{ majorSec: 1, minorDivisions: 5 },
	{ majorSec: 2, minorDivisions: 4 },
	{ majorSec: 5, minorDivisions: 5 },
	{ majorSec: 10, minorDivisions: 5 },
	{ majorSec: 15, minorDivisions: 3 },
	{ majorSec: 30, minorDivisions: 3 },
	{ majorSec: 60, minorDivisions: 4 },
	{ majorSec: 120, minorDivisions: 4 },
	{ majorSec: 300, minorDivisions: 5 },
];

export function computeRulerTickStep(pxPerSec: number): {
	majorSec: number;
	minorDivisions: number;
} {
	const safePx = Math.max(1, Number.isFinite(pxPerSec) ? pxPerSec : DEFAULT_TIMELINE_PX_PER_SEC);
	for (const candidate of RULER_TICK_CANDIDATES) {
		if (candidate.majorSec * safePx >= 72) {
			return candidate;
		}
	}
	return RULER_TICK_CANDIDATES[RULER_TICK_CANDIDATES.length - 1];
}

export function formatRulerTime(sec: number, majorSec: number): string {
	const safe = Math.max(0, Number.isFinite(sec) ? sec : 0);
	if (majorSec < 1) {
		const tenths = Math.round(safe * 10);
		const totalWholeSec = Math.floor(tenths / 10);
		const frac = tenths % 10;
		const mins = Math.floor(totalWholeSec / 60);
		const secs = totalWholeSec % 60;
		return `${mins}:${String(secs).padStart(2, '0')}.${frac}`;
	}
	const whole = Math.round(safe);
	const mins = Math.floor(whole / 60);
	const secs = whole % 60;
	return `${mins}:${String(secs).padStart(2, '0')}`;
}

const SPLIT_TRACK_PRIORITY: Readonly<Record<EditorTrackKind, number>> = {
	video: 0,
	'audio-vo': 1,
	'audio-bgm': 2,
	'audio-sfx': 3,
};

export function findSplittableClipAtTime(
	clips: EditorTimelineClip[],
	playheadSec: number,
	selectedClipId?: string | null,
): EditorTimelineClip | null {
	if (!Number.isFinite(playheadSec) || clips.length === 0) return null;
	const minHalf = 0.1;
	const isSplittable = (c: EditorTimelineClip): boolean =>
		playheadSec > c.startSec + minHalf && playheadSec < c.startSec + c.durationSec - minHalf;

	if (selectedClipId) {
		const selected = clips.find((c) => c.id === selectedClipId);
		if (selected && isSplittable(selected)) {
			return selected;
		}
	}

	const candidates = clips.filter(isSplittable);
	if (candidates.length === 0) return null;
	candidates.sort(
		(a, b) =>
			(SPLIT_TRACK_PRIORITY[a.track] ?? 9) - (SPLIT_TRACK_PRIORITY[b.track] ?? 9) ||
			a.startSec - b.startSec,
	);
	return candidates[0];
}

export function parseAspectNumeric(aspectRatio: string): number {
	const [wRaw, hRaw] = aspectRatio.split(':').map(Number);
	if (Number.isFinite(wRaw) && Number.isFinite(hRaw) && wRaw > 0 && hRaw > 0) {
		return wRaw / hRaw;
	}
	return 16 / 9;
}

export function computeClipTargetTime(
	clip: Pick<EditorTimelineClip, 'startSec' | 'trimStartSec' | 'speed'>,
	playheadSec: number,
	mediaDurationSec?: number,
): number {
	const speed = clampNum(clip.speed ?? 1, 0.5, 2.0);
	const raw = Math.max(0, (clip.trimStartSec ?? 0) + (playheadSec - clip.startSec) * speed);
	if (
		mediaDurationSec !== undefined &&
		Number.isFinite(mediaDurationSec) &&
		mediaDurationSec > 0.05
	) {
		return Math.min(Math.max(0, mediaDurationSec - 0.02), raw);
	}
	return raw;
}

// ── Calliope additions ──────────────────────────────────────────────────────

/** Video-track clips that start before the previous one ends. The export plays
 * clips in order with no overlap (the later one waits), so the UI warns. */
export function countVideoOverlaps(clips: EditorTimelineClip[]): number {
	const video = clips.filter((c) => c.track === 'video').sort((a, b) => a.startSec - b.startSec);
	let overlaps = 0;
	for (let i = 1; i < video.length; i++) {
		if (video[i].startSec < roundSec(video[i - 1].startSec + video[i - 1].durationSec) - 0.001) {
			overlaps += 1;
		}
	}
	return overlaps;
}

/** A fresh media clip as "Add" places it (opentv `addAssetToTimeline`). */
export function newTimelineClip(args: {
	id: string;
	label: string;
	kind: 'video' | 'image' | 'audio';
	assetPath: string;
	track: EditorTrackKind;
	startSec: number;
	durationSec: number;
	sourceDurationSec?: number;
	thumbnailUrl?: string;
	clipId?: number;
}): EditorTimelineClip {
	const isAudio = args.kind === 'audio';
	return {
		id: args.id,
		label: args.label,
		track: args.track,
		assetPath: args.assetPath,
		kind: args.kind,
		startSec: roundSec(args.startSec),
		durationSec: args.durationSec,
		sourceDurationSec: args.sourceDurationSec,
		trimStartSec: 0,
		trimEndSec: args.durationSec,
		speed: 1,
		volume: args.track === 'audio-bgm' ? 0.25 : args.track === 'audio-sfx' ? 0.8 : 1,
		muted: false,
		brightness: isAudio ? undefined : 0,
		contrast: isAudio ? undefined : 1,
		saturation: isAudio ? undefined : 1,
		filterPreset: isAudio ? undefined : 'none',
		transitionIn: isAudio ? undefined : 'none',
		transitionDurationSec: isAudio ? undefined : 0.5,
		clipId: args.clipId,
		thumbnailUrl: args.thumbnailUrl,
	};
}

/** End of the last clip on a track group (where "Add" appends). */
export function trackEndSec(clips: EditorTimelineClip[], track: EditorTrackKind): number {
	let end = 0;
	for (const clip of clips) {
		// BGM and SFX share the A2 lane: they append after each other.
		const sameLane = clip.track === track || (isAudioLane(track) && isAudioLane(clip.track));
		if (sameLane) end = Math.max(end, roundSec(clip.startSec + clip.durationSec));
	}
	return end;
}

function isAudioLane(track: EditorTrackKind): boolean {
	return track === 'audio-bgm' || track === 'audio-sfx';
}

export const SUBTITLE_STYLES: ReadonlyArray<{
	id: SubtitleStyleKind;
	cssClass: string;
}> = [
	{ id: 'classic', cssClass: 'style-classic' },
	{ id: 'cinema', cssClass: 'style-cinema' },
	{ id: 'vivid', cssClass: 'style-vivid' },
];

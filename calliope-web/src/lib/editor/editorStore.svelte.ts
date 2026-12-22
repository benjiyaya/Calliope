/**
 * Video editor state for one project (Svelte 5 runes).
 *
 * The state layer of opentv's `VideoEditorWorkbench`, ported to a store so the
 * Svelte components stay thin: the timeline document with a 40-entry undo stack
 * (one entry per gesture — drags commit once on pointer-up), the playhead,
 * selection, zoom/snap, the media-target filter, probe-driven duration
 * reconciliation, a debounced retried autosave, and the export flow
 * (flush → enqueue → watch → download).
 *
 * Calliope differences from opentv (which keeps the timeline inside a canvas
 * node): the cut is project-scoped and lives in `edit_timeline`, and the export
 * renders the SAVED document on the server — so an export always flushes first.
 *
 * Ported from nexu-io/opentv
 * `web/src/components/workbenches/videoeditor/VideoEditorWorkbench.tsx`
 * (Apache-2.0).
 */
import { assetUrl, jobsApi, timelineApi, type Job } from '$lib/api';
import { t } from '$lib/i18n.svelte';
import { toast } from '$lib/toast';
import { createSaveQueue, type SaveStatus } from './saveQueue';
import * as U from './timelineUtils';
import type {
	EditorAspectRatio,
	EditorResolution,
	EditorSubtitleItem,
	EditorTimelineClip,
	EditorTimelineState,
	EditorTrackKind,
	SubtitleMode,
	SubtitleStyleKind,
} from './types';

const HISTORY_LIMIT = 40;
/** The inspector's Output FPS choices; a fresh seed votes the nearest. */
export const FPS_CHOICES = [24, 30, 60] as const;
export const ASPECT_OPTIONS: readonly EditorAspectRatio[] = ['16:9', '9:16', '1:1', '4:3'];
export const RESOLUTION_OPTIONS: readonly EditorResolution[] = ['720p', '1080p'];

const EXPORT_POLL_MS = 1000;
const EXPORT_TIMEOUT_MS = 30 * 60 * 1000;

export interface EditorSelection {
	kind: 'clip' | 'subtitle';
	id: string;
}

/** One entry of the media bin (a rendered clip, an asset, an upload). */
export interface MediaBinItem {
	id: string;
	label: string;
	kind: 'image' | 'video' | 'audio';
	/** Absolute path under the assets dir, served by `/api/file`. */
	path: string;
	/** Known duration (probed or planned); probed when absent. */
	durationSec?: number;
	role?: 'voiceover' | 'bgm' | 'sfx';
	trackHint?: EditorTrackKind;
	thumbnailUrl?: string | null;
	/** The project clip this is a render of (drives the "on timeline" badge). */
	clipId?: number;
}

export type MediaBinTab = 'clips' | 'assets' | 'subtitles';

function emptyDoc(): EditorTimelineState {
	return {
		aspectRatio: '16:9',
		fps: 24,
		resolution: '1080p',
		clips: [],
		subtitles: [],
		burnSubtitles: false,
		softSubtitles: true,
		keepClipAudio: true,
	};
}

/** Drop null-valued keys: an optional field is ABSENT, never null. The server
 * stopped writing nulls, but a cut saved before that rule (or by another
 * client) may carry them, and the editor's `=== undefined` checks must hold —
 * observed live: `"sourceDurationSec": null` made the seeded clips look
 * already-probed, so their real lengths were never adopted. */
function compact<T extends object>(value: T): T {
	const out: Record<string, unknown> = {};
	for (const [key, field] of Object.entries(value)) {
		if (field !== null) out[key] = field;
	}
	return out as T;
}

/** Fill defaults defensively: a document written by an older client must not
 * crash the editor (opentv `resolveStageState` does the same for its stage). */
export function normalizeDoc(
	incoming: Partial<EditorTimelineState> | null | undefined,
): EditorTimelineState {
	const source = incoming ?? {};
	const fps = Number(source.fps);
	return {
		...emptyDoc(),
		...compact(source),
		aspectRatio: U.normalizeTimelineAspectRatio(source.aspectRatio),
		fps: Number.isFinite(fps) && fps > 0 ? fps : emptyDoc().fps,
		resolution: source.resolution === '720p' ? '720p' : '1080p',
		clips: Array.isArray(source.clips) ? source.clips.map(compact) : [],
		subtitles: Array.isArray(source.subtitles) ? source.subtitles.map(compact) : [],
	};
}

function uid(prefix: string): string {
	return typeof crypto !== 'undefined' && 'randomUUID' in crypto
		? `${prefix}-${crypto.randomUUID().slice(0, 8)}`
		: `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
}

function errorMessage(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

function downloadUrl(url: string, filename: string): void {
	const anchor = document.createElement('a');
	anchor.href = url;
	anchor.download = filename;
	document.body.appendChild(anchor);
	anchor.click();
	anchor.remove();
}

/** Everything the render depends on, as stable JSON — an unchanged cut is not
 * rendered twice (opentv `computeExportSignature`). */
export function computeExportSignature(timeline: EditorTimelineState): string {
	const clips = [...timeline.clips]
		.sort((a, b) => `${a.track}:${a.id}`.localeCompare(`${b.track}:${b.id}`))
		.map((c) => [
			c.id,
			c.track,
			c.assetPath,
			c.kind,
			c.startSec,
			c.durationSec,
			c.trimStartSec,
			c.trimEndSec,
			c.speed,
			c.volume,
			c.muted,
			c.brightness,
			c.contrast,
			c.saturation,
			c.filterPreset,
			c.transitionIn,
			c.transitionDurationSec,
		]);
	const subs = timeline.subtitles
		.filter((s) => s.text.trim())
		.sort((a, b) => a.startSec - b.startSec)
		.map((s) => [
			s.startSec,
			s.endSec,
			s.text,
			s.style ?? timeline.defaultSubtitleStyle ?? 'classic',
		]);
	return JSON.stringify([
		timeline.aspectRatio,
		timeline.resolution,
		timeline.fps,
		timeline.keepClipAudio ?? true,
		U.subtitleMode(timeline),
		clips,
		subs,
	]);
}

export interface UpscaleTarget {
	clipId: string;
	path: string;
	label: string;
}

export function createEditorStore(projectId: number) {
	let doc = $state<EditorTimelineState>(emptyDoc());
	let updatedAt = $state<string | null>(null);
	let persisted = $state(false);
	let loaded = $state(false);
	let loadError = $state('');

	let playhead = $state(0);
	let playing = $state(false);
	let previewMuted = $state(false);
	let selection = $state<EditorSelection | null>(null);

	let history = $state<EditorTimelineState[]>([]);
	let future = $state<EditorTimelineState[]>([]);
	let suppressHistory = false;

	let pxPerSec = $state<number>(U.DEFAULT_TIMELINE_PX_PER_SEC);
	let snapEnabled = $state(true);
	let timelineHeight = $state(296);
	let mediaTarget = $state<U.MediaTarget | null>(null);
	let upscaleTarget = $state<UpscaleTarget | null>(null);
	let binTab = $state<MediaBinTab>('clips');
	let missingSources = $state<string[]>([]);

	let saveStatus = $state<SaveStatus>('synced');
	let exporting = $state(false);
	let exportJob = $state<Job | null>(null);
	let exportError = $state('');
	let lastDownloadUrl = $state<string | null>(null);
	let lastRenderSignature = '';
	let pollTimer: ReturnType<typeof setTimeout> | null = null;

	let reconciler: ReturnType<typeof U.createDurationReconciler> | null = null;

	function withoutHistory<T>(fn: () => T): T {
		suppressHistory = true;
		try {
			return fn();
		} finally {
			suppressHistory = false;
		}
	}

	// ── persistence ───────────────────────────────────────────────────

	const queue = createSaveQueue<EditorTimelineState>({
		write: async (snapshot) => {
			const res = await timelineApi.save(projectId, snapshot, updatedAt);
			updatedAt = res.updated_at;
			persisted = true;
		},
		isConflict: (error) => error instanceof Error && error.message.startsWith('409'),
		onConflict: async () => {
			toast.info(t('editor.reloadedElsewhere'));
			await reload();
		},
		onStatus: (next) => {
			saveStatus = next;
		},
	});

	function applyServer(next: EditorTimelineState, at: string | null, isPersisted: boolean) {
		queue.discard();
		doc = normalizeDoc(next);
		updatedAt = at;
		persisted = isPersisted;
		reconciler = U.createDurationReconciler(doc.clips);
		history = [];
		future = [];
		lastRenderSignature = '';
		// The export stamps the movie it produced onto the saved cut, so the last
		// export stays previewable across reloads. Its signature is not stored:
		// a Download after reopening renders again rather than assume the file
		// still matches the cut.
		lastDownloadUrl = doc.lastRenderedAssetPath ? assetUrl(doc.lastRenderedAssetPath) : null;
		loaded = true;
		loadError = '';
		if (selection && !findSelected(selection)) selection = null;
		const total = U.computeActualContentEndSec(doc);
		if (playhead > total) playhead = total;
	}

	async function reload() {
		const res = await timelineApi.get(projectId);
		applyServer(res.timeline, res.updated_at, res.persisted);
	}

	/** Open the editor: load (or seed), then correct placeholder durations. */
	async function load(): Promise<void> {
		try {
			const res = await timelineApi.get(projectId);
			applyServer(res.timeline, res.updated_at, res.persisted);
			// A never-saved seed also adopts the clips' own frame rate.
			await probeSources({ voteFps: !res.persisted });
		} catch (error) {
			loadError = errorMessage(error);
			loaded = true;
		}
	}

	/** Drop the saved cut and go back to the auto-seed. */
	async function reset(): Promise<void> {
		const res = await timelineApi.reset(projectId);
		applyServer(res.timeline, res.updated_at, res.persisted);
		toast.success(t('editor.timelineReset'));
	}

	// ── document edits ────────────────────────────────────────────────

	function findSelected(target: EditorSelection): EditorTimelineClip | EditorSubtitleItem | null {
		if (target.kind === 'clip') return doc.clips.find((c) => c.id === target.id) ?? null;
		return doc.subtitles.find((s) => s.id === target.id) ?? null;
	}

	// `$state` narrowing does not carry into callbacks — read `selection` once.
	function selectedClipOf(): EditorTimelineClip | null {
		const target = selection;
		if (target?.kind !== 'clip') return null;
		return doc.clips.find((c) => c.id === target.id) ?? null;
	}

	function selectedSubtitleOf(): EditorSubtitleItem | null {
		const target = selection;
		if (target?.kind !== 'subtitle') return null;
		return doc.subtitles.find((s) => s.id === target.id) ?? null;
	}

	function setTimeline(next: EditorTimelineState, record = true): void {
		const before = doc;
		if (before === next) return;
		doc = next;
		reconciler?.recordEdits(before.clips, next.clips);
		if (record && !suppressHistory) {
			history = [...history.slice(-(HISTORY_LIMIT - 1)), before];
			future = [];
		}
		queue.enqueue(next);
	}

	/** A drag/trim/slider gesture: live updates used `record=false`; this
	 * records the whole gesture as exactly one history entry. */
	function commitSnapshot(before: EditorTimelineState, after: EditorTimelineState): void {
		if (before === after) return;
		doc = after;
		reconciler?.recordEdits(before.clips, after.clips);
		history = [...history.slice(-(HISTORY_LIMIT - 1)), before];
		future = [];
		queue.enqueue(after);
	}

	function validateSelection(): void {
		if (selection && !findSelected(selection)) selection = null;
	}

	function undo(): void {
		if (history.length === 0) return;
		const previous = history[history.length - 1];
		const before = doc;
		withoutHistory(() => {
			future = [doc, ...future].slice(0, HISTORY_LIMIT);
			history = history.slice(0, -1);
			doc = previous;
		});
		reconciler?.recordEdits(before.clips, previous.clips);
		validateSelection();
		queue.enqueue(doc);
	}

	function redo(): void {
		if (future.length === 0) return;
		const next = future[0];
		const before = doc;
		withoutHistory(() => {
			history = [...history.slice(-(HISTORY_LIMIT - 1)), doc];
			doc = next;
			future = future.slice(1);
		});
		reconciler?.recordEdits(before.clips, next.clips);
		validateSelection();
		queue.enqueue(doc);
	}

	function patchClip(id: string, patch: Partial<EditorTimelineClip>, record = true): void {
		setTimeline(
			{
				...doc,
				clips: doc.clips.map((c) => (c.id === id ? { ...c, ...patch } : c)),
			},
			record,
		);
	}

	function patchClips(
		patch: (clip: EditorTimelineClip) => EditorTimelineClip | null,
		record = true,
	): void {
		setTimeline({ ...doc, clips: doc.clips.map((c) => patch(c) ?? c) }, record);
	}

	function selectClip(id: string | null): void {
		selection = id == null ? null : { kind: 'clip', id };
	}

	function selectSubtitle(id: string | null): void {
		selection = id == null ? null : { kind: 'subtitle', id };
	}

	function splitAtPlayhead(): void {
		const target = U.findSplittableClipAtTime(doc.clips, playhead, selectedClipOf()?.id);
		if (!target) return;
		const clips = U.splitClipAtTime(doc.clips, target.id, playhead);
		if (clips === doc.clips) return;
		setTimeline({ ...doc, clips });
		// The right half is the new shot; keep the user on it.
		selectClip(`${target.id}-s${Math.round(playhead * 100)}`);
	}

	function duplicateSelection(): void {
		if (!selection) return;
		if (selection.kind === 'clip') {
			const source = selectedClipOf();
			if (!source) return;
			const copy: EditorTimelineClip = {
				...source,
				id: uid('clip'),
				startSec: U.roundSec(source.startSec + source.durationSec),
				transitionIn: 'none',
				clipId: undefined,
			};
			setTimeline({ ...doc, clips: [...doc.clips, copy] });
			selectClip(copy.id);
			return;
		}
		const source = selectedSubtitleOf();
		if (!source) return;
		const lastEnd = doc.subtitles.reduce((max, s) => Math.max(max, s.endSec), 0);
		const copy: EditorSubtitleItem = {
			...source,
			id: uid('sub'),
			startSec: U.roundSec(lastEnd),
			endSec: U.roundSec(lastEnd + Math.max(0.5, source.endSec - source.startSec)),
		};
		setTimeline({ ...doc, subtitles: [...doc.subtitles, copy] });
		selectSubtitle(copy.id);
	}

	function deleteSelection(): void {
		const target = selection;
		if (!target) return;
		if (target.kind === 'clip') {
			setTimeline({
				...doc,
				clips: doc.clips.filter((c) => c.id !== target.id),
			});
		} else {
			setTimeline({
				...doc,
				subtitles: doc.subtitles.filter((s) => s.id !== target.id),
			});
		}
		selection = null;
	}

	function closeGaps(): void {
		setTimeline({ ...doc, clips: U.rippleCompactVideoTrack(doc.clips) });
	}

	function setTrackMute(kinds: EditorTrackKind[]): void {
		const inKinds = doc.clips.filter((c) => kinds.includes(c.track));
		if (inKinds.length === 0) return;
		const allMuted = inKinds.every((c) => c.muted === true);
		patchClips((c) => (kinds.includes(c.track) ? { ...c, muted: !allMuted } : c));
	}

	// ── subtitles ─────────────────────────────────────────────────────

	function setSubtitleMode(mode: SubtitleMode): void {
		setTimeline(U.withSubtitleMode(doc, mode));
	}

	/** opentv forces burn on when a cue is added or imported by hand: the user
	 * asked for captions, so they land in the picture. (The auto-seed alone
	 * ships soft.) */
	function addSubtitle(): void {
		const cue: EditorSubtitleItem = {
			id: uid('sub'),
			startSec: U.roundSec(playhead),
			endSec: U.roundSec(playhead + 2.5),
			text: '',
		};
		setTimeline(U.withSubtitleMode({ ...doc, subtitles: [...doc.subtitles, cue] }, 'burn'));
		selectSubtitle(cue.id);
	}

	/** Merge script cues, deduped by start time + text (opentv "From Script"). */
	function importSubtitles(cues: EditorSubtitleItem[]): number {
		const have = new Set(doc.subtitles.map((s) => `${U.roundSec(s.startSec)}:${s.text.trim()}`));
		const fresh = cues.filter(
			(c) => c.text.trim() && !have.has(`${U.roundSec(c.startSec)}:${c.text.trim()}`),
		);
		if (fresh.length === 0) return 0;
		setTimeline(
			U.withSubtitleMode(
				{
					...doc,
					subtitles: [...doc.subtitles, ...fresh].sort((a, b) => a.startSec - b.startSec),
				},
				'burn',
			),
		);
		return fresh.length;
	}

	function patchSubtitle(id: string, patch: Partial<EditorSubtitleItem>, record = true): void {
		setTimeline(
			{
				...doc,
				subtitles: doc.subtitles.map((s) => (s.id === id ? { ...s, ...patch } : s)),
			},
			record,
		);
	}

	function applyStyleToAll(style: SubtitleStyleKind): void {
		setTimeline({
			...doc,
			defaultSubtitleStyle: style,
			subtitles: doc.subtitles.map((s) => ({ ...s, style })),
		});
	}

	// ── project settings ──────────────────────────────────────────────

	function setAspectRatio(aspectRatio: EditorAspectRatio): void {
		setTimeline({ ...doc, aspectRatio });
	}
	function setResolution(resolution: EditorResolution): void {
		setTimeline({ ...doc, resolution });
	}
	function setFps(fps: number): void {
		if (!FPS_CHOICES.includes(fps as (typeof FPS_CHOICES)[number])) return;
		setTimeline({ ...doc, fps });
	}
	function setKeepClipAudio(keepClipAudio: boolean): void {
		setTimeline({ ...doc, keepClipAudio });
	}

	// ── media bin / adding ────────────────────────────────────────────

	/** Open the RTX VSR upscale dialog for a video clip (right-click / inspector). */
	function openUpscale(clipId: string): void {
		const clip = doc.clips.find((c) => c.id === clipId);
		if (!clip || clip.track !== 'video' || clip.kind !== 'video') return;
		selectClip(clipId);
		upscaleTarget = { clipId, path: clip.assetPath, label: clip.label };
	}

	function closeUpscale(): void {
		upscaleTarget = null;
	}

	/** Point every timeline clip that uses oldPath at the upscaled file.
	 * VSR preserves frame count, fps, duration and audio, so trims and
	 * transitions stay valid. One undo entry. Returns clips changed. */
	function replaceClipAsset(oldPath: string, newPath: string): number {
		let changed = 0;
		const clips = doc.clips.map((clip) => {
			if (clip.assetPath !== oldPath) return clip;
			changed += 1;
			return {
				...clip,
				assetPath: newPath,
				thumbnailUrl: `${assetUrl(newPath)}#t=0.1`,
			};
		});
		if (changed === 0) return 0;
		setTimeline({ ...doc, clips });
		return changed;
	}

	function requestAddMedia(target: U.MediaTarget | null): void {
		mediaTarget = target;
		if (target) {
			binTab =
				target === 'video' && doc.clips.some((c) => c.track === 'video') ? 'clips' : 'assets';
		}
	}

	function setBinTab(tab: MediaBinTab): void {
		binTab = tab;
		if (tab === 'subtitles') mediaTarget = null;
	}

	async function probeDuration(path: string): Promise<number | undefined> {
		const res = await timelineApi.probe(projectId, [path]);
		const info = res.media[path];
		return info?.exists ? info.durationSec : undefined;
	}

	/** "Add": append to the END of the target track (opentv behavior — never at
	 * the playhead). Video/images → V1; audio → the requested voice/BGM lane,
	 * else by role hint, else A1. */
	async function addMedia(item: MediaBinItem): Promise<void> {
		if (mediaTarget && !U.matchesMediaTarget(item.kind, mediaTarget)) {
			toast.error(t('editor.mediaTargetMismatch', { target: trackLabel(mediaTarget) }));
			return;
		}
		let durationSec = item.durationSec;
		if (!durationSec && item.kind !== 'image') {
			durationSec =
				(await probeDuration(item.path).catch(() => undefined)) ??
				(item.kind === 'audio' ? U.DEFAULT_AUDIO_DURATION_SEC : U.DEFAULT_VIDEO_DURATION_SEC);
		}
		durationSec = Math.max(
			U.MIN_CLIP_DURATION_SEC,
			durationSec ??
				(item.kind === 'image' ? U.DEFAULT_IMAGE_DURATION_SEC : U.DEFAULT_VIDEO_DURATION_SEC),
		);
		const track = U.resolveMediaTrack(item, mediaTarget, item.trackHint);
		const startSec = U.trackEndSec(doc.clips, track);
		const clip = U.newTimelineClip({
			id: uid('clip'),
			label: item.label,
			kind: item.kind,
			assetPath: item.path,
			track,
			startSec,
			durationSec: U.roundSec(durationSec),
			sourceDurationSec: item.kind === 'image' ? undefined : U.roundSec(durationSec),
			thumbnailUrl: item.thumbnailUrl ?? undefined,
			clipId: item.clipId,
		});
		setTimeline({ ...doc, clips: [...doc.clips, clip] });
		selectClip(clip.id);
		mediaTarget = null;
		toast.success(t('editor.addedToTimeline', { label: item.label }));
	}

	/** One batch ffprobe for every source: flags missing files and corrects the
	 * durations of untouched placeholder clips (opentv's duration reconciler). */
	async function probeSources({ voteFps = false }: { voteFps?: boolean } = {}): Promise<void> {
		const paths = [...new Set(doc.clips.filter((c) => c.kind !== 'image').map((c) => c.assetPath))];
		if (paths.length === 0) {
			missingSources = [];
			return;
		}
		const res = await timelineApi.probe(projectId, paths);
		const media = res.media;
		missingSources = paths.filter((p) => !media[p]?.exists);
		const before = doc;
		const clips =
			reconciler?.reconcile(doc.clips, (clip) => {
				const info = media[clip.assetPath];
				return info?.exists && info.durationSec ? info.durationSec : undefined;
			}) ?? doc.clips;
		let next: EditorTimelineState = { ...doc, clips };
		if (voteFps) next = { ...next, fps: voteFrameRate(paths.map((p) => media[p]?.fps)) };
		if (JSON.stringify(before) !== JSON.stringify(next)) {
			// Server corrections are not user edits: no undo entry, but saved.
			withoutHistory(() => setTimeline(next, false));
		}
	}

	/** The preview's loadedmetadata knows the real length — feed it back. */
	function resolveClipSourceDuration(clipId: string, durationSec: number): void {
		const target = doc.clips.find((c) => c.id === clipId);
		if (!target || !Number.isFinite(durationSec) || durationSec <= 0) return;
		if (
			target.sourceDurationSec !== undefined &&
			Math.abs(target.sourceDurationSec - durationSec) < 0.05
		)
			return;
		const clips =
			reconciler?.reconcile(doc.clips, (clip) => (clip.id === clipId ? durationSec : undefined)) ??
			doc.clips;
		// A server/media correction is not a user edit: no undo entry, but saved.
		if (clips !== doc.clips) withoutHistory(() => setTimeline({ ...doc, clips }, false));
	}

	function trackLabel(track: U.MediaTarget): string {
		if (track === 'video') return t('editor.trackVideo');
		if (track === 'audio-vo') return t('editor.trackVoiceover');
		return t('editor.trackBgmSfx');
	}

	function voteFrameRate(votes: Array<number | undefined>): number {
		const counts = new Map<number, number>();
		for (const vote of votes) {
			if (!vote) continue;
			const key = Math.round(vote);
			counts.set(key, (counts.get(key) ?? 0) + 1);
		}
		if (counts.size === 0) return doc.fps;
		const best = Math.max(...counts.values());
		const winner = Math.min(
			...[...counts.entries()].filter(([, n]) => n === best).map(([fps]) => fps),
		);
		return FPS_CHOICES.reduce(
			(nearest, fps) => (Math.abs(fps - winner) < Math.abs(nearest - winner) ? fps : nearest),
			FPS_CHOICES[0] as number,
		);
	}

	// ── export ────────────────────────────────────────────────────────

	function stopPolling(): void {
		if (pollTimer) clearTimeout(pollTimer);
		pollTimer = null;
	}

	async function watchExport(
		jobId: number,
		signature: string,
		filenameBase: string,
	): Promise<void> {
		const deadline = Date.now() + EXPORT_TIMEOUT_MS;
		while (Date.now() < deadline) {
			const job = (await jobsApi.list(projectId)).find((j) => j.id === jobId) ?? null;
			exportJob = job;
			if (!job) break;
			if (job.status === 'done') {
				const movie = (job.output_paths ?? []).find((p) => /\.mp4$/i.test(p)) ?? null;
				const url = assetUrl(movie);
				if (!url) throw new Error(t('editor.exportNoMovie'));
				lastDownloadUrl = url;
				lastRenderSignature = signature;
				downloadUrl(url, `${filenameBase}.mp4`);
				toast.success(t('editor.exportDone'));
				return;
			}
			if (job.status === 'failed' || job.status === 'cancelled') {
				throw new Error(job.error || t('editor.exportFailed'));
			}
			await new Promise<void>((resolve) => {
				pollTimer = setTimeout(resolve, EXPORT_POLL_MS);
			});
		}
		throw new Error(t('editor.exportTimeout'));
	}

	/** Download Video: preflight → flush the autosave → export job → download.
	 * An unchanged cut is downloaded again instead of re-rendered. */
	async function exportCut(filenameBase = 'calliope-cut'): Promise<void> {
		if (exporting) return;
		if (!doc.clips.some((c) => c.track === 'video')) {
			toast.error(t('editor.noVideoClips'));
			return;
		}
		const signature = computeExportSignature(doc);
		if (signature === lastRenderSignature && lastDownloadUrl) {
			downloadUrl(lastDownloadUrl, `${filenameBase}.mp4`);
			return;
		}
		await probeSources().catch(() => undefined);
		const missing = doc.clips.find(
			(c) => missingSources.includes(c.assetPath) && (c.track === 'video' || !c.muted),
		);
		if (missing) {
			selectClip(missing.id);
			playhead = missing.startSec;
			playing = false;
			toast.error(
				t('editor.missingMedia', {
					n: doc.clips.filter((c) => missingSources.includes(c.assetPath)).length,
					label: missing.label,
					time: U.formatTimecode(missing.startSec, doc.fps),
				}),
			);
			return;
		}
		try {
			await queue.flush();
		} catch (error) {
			toast.error(t('editor.saveFailedExport', { message: errorMessage(error) }));
			return;
		}
		exporting = true;
		exportError = '';
		try {
			const res = await jobsApi.exportFilm(projectId, { source: 'timeline' });
			exportJob = res.job;
			await watchExport(res.job.id, signature, filenameBase);
		} catch (error) {
			exportError = errorMessage(error);
			toast.error(exportError);
		} finally {
			stopPolling();
			exporting = false;
		}
	}

	async function cancelExport(): Promise<void> {
		if (!exportJob) return;
		try {
			await jobsApi.cancel(exportJob.id);
		} catch (error) {
			toast.error(errorMessage(error));
		}
	}

	// ── playhead ──────────────────────────────────────────────────────

	function seek(seconds: number): void {
		playhead = U.clampNum(U.roundSec(seconds), 0, U.computeActualContentEndSec(doc));
	}

	function nudge(delta: number): void {
		playing = false;
		seek(Number((playhead + delta).toFixed(2)));
	}

	function togglePlay(): void {
		const total = U.computeActualContentEndSec(doc);
		if (total <= 0) return;
		if (!playing && playhead >= total - 0.05) playhead = 0;
		playing = !playing;
	}

	function dispose(): void {
		stopPolling();
		queue.dispose();
	}

	return {
		projectId,
		// state
		get timeline() {
			return doc;
		},
		get updatedAt() {
			return updatedAt;
		},
		get persisted() {
			return persisted;
		},
		get loaded() {
			return loaded;
		},
		get loadError() {
			return loadError;
		},
		get playhead() {
			return playhead;
		},
		set playhead(seconds: number) {
			playhead = Math.max(0, Number.isFinite(seconds) ? seconds : 0);
		},
		get playing() {
			return playing;
		},
		set playing(value: boolean) {
			playing = value;
		},
		get previewMuted() {
			return previewMuted;
		},
		set previewMuted(value: boolean) {
			previewMuted = value;
		},
		get selection() {
			return selection;
		},
		get selectedClip() {
			return selectedClipOf();
		},
		get selectedSubtitle() {
			return selectedSubtitleOf();
		},
		get canUndo() {
			return history.length > 0;
		},
		get canRedo() {
			return future.length > 0;
		},
		get pxPerSec() {
			return pxPerSec;
		},
		set pxPerSec(value: number) {
			pxPerSec = U.clampNum(value, U.MIN_TIMELINE_PX_PER_SEC, U.MAX_TIMELINE_PX_PER_SEC);
		},
		get snapEnabled() {
			return snapEnabled;
		},
		set snapEnabled(value: boolean) {
			snapEnabled = value;
		},
		get timelineHeight() {
			return timelineHeight;
		},
		set timelineHeight(value: number) {
			timelineHeight = value;
		},
		get mediaTarget() {
			return mediaTarget;
		},
		get upscaleTarget() {
			return upscaleTarget;
		},
		set mediaTarget(value: U.MediaTarget | null) {
			mediaTarget = value;
		},
		get binTab() {
			return binTab;
		},
		get missingSources() {
			return missingSources;
		},
		get saveStatus() {
			return saveStatus;
		},
		get hasUnsavedChanges() {
			return saveStatus !== 'synced';
		},
		get exporting() {
			return exporting;
		},
		get exportJob() {
			return exportJob;
		},
		get exportError() {
			return exportError;
		},
		get lastDownloadUrl() {
			return lastDownloadUrl;
		},
		// derived
		get totalDuration() {
			return U.computeActualContentEndSec(doc);
		},
		get videoClipCount() {
			return doc.clips.filter((c) => c.track === 'video').length;
		},
		get audioClipCount() {
			return doc.clips.filter((c) => c.track !== 'video').length;
		},
		get subtitleCount() {
			return doc.subtitles.filter((s) => s.text.trim().length > 0).length;
		},
		get subtitleMode() {
			return U.subtitleMode(doc);
		},
		get videoOverlaps() {
			return U.countVideoOverlaps(doc.clips);
		},
		get splittableAtPlayhead() {
			return U.findSplittableClipAtTime(doc.clips, playhead, selectedClipOf()?.id);
		},
		get activeAtPlayhead() {
			return U.findActiveClipsAtTime(doc, playhead);
		},
		// sync
		load,
		reload,
		reset,
		flushSave: () => queue.flush(),
		retrySave: () => queue.retry(),
		dispose,
		// document edits
		setTimeline,
		commitSnapshot,
		undo,
		redo,
		patchClip,
		patchClips,
		selectClip,
		selectSubtitle,
		splitAtPlayhead,
		duplicateSelection,
		deleteSelection,
		closeGaps,
		setTrackMute,
		// subtitles
		setSubtitleMode,
		addSubtitle,
		importSubtitles,
		patchSubtitle,
		applyStyleToAll,
		// settings
		setAspectRatio,
		setResolution,
		setFps,
		setKeepClipAudio,
		// media
		requestAddMedia,
		openUpscale,
		closeUpscale,
		replaceClipAsset,
		setBinTab,
		addMedia,
		probeSources,
		resolveClipSourceDuration,
		// export
		exportCut,
		cancelExport,
		// playhead
		seek,
		nudge,
		togglePlay,
	};
}

export type EditorStore = ReturnType<typeof createEditorStore>;

<!--
	Ported from nexu-io/opentv web/src/components/workbenches/videoeditor/EditorTimeline.tsx (Apache-2.0).
-->
<script lang="ts">
	/**
	 * The multitrack timeline: ruler + playhead, four lanes (V1 / T1 / A1 / A2)
	 * with per-track header controls, clip/subtitle drag + trim with magnetic
	 * snapping, and the zoom/fit toolbar. Live drag updates go through
	 * `editor.setTimeline(next, false)`; one gesture commits exactly one undo
	 * entry via `editor.commitSnapshot(before, after)` on pointer-up.
	 *
	 * React → Svelte mapping: the zustand `playhead` store became the shared
	 * `editor` store, `usePlayheadPosition` became an `$effect` that writes
	 * `style.left` directly (so the ~60Hz RAF clock never re-renders the clip
	 * list), and open-design-ui's `IconButton` became a plain `otv-ve-tb-btn`
	 * button styled in the scoped block below (the ported stylesheet has no
	 * icon-button rule of its own).
	 */
	import { assetUrl } from '$lib/api';
	import Button from '$lib/components/ui/Button.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Slider from '$lib/components/ui/Slider.svelte';
	import type { EditorStore } from '$lib/editor/editorStore.svelte';
	import {
		MAX_TIMELINE_PX_PER_SEC,
		MIN_CLIP_DURATION_SEC,
		MIN_TIMELINE_PX_PER_SEC,
		clampNum,
		computeActualContentEndSec,
		computeFitPxPerSec,
		computeRulerTickStep,
		computeTimelineDuration,
		computeZoomedPxPerSec,
		formatRulerTime,
		pxPerSecToZoomSlider,
		roundSec,
		zoomSliderToPxPerSec,
	} from '$lib/editor/timelineUtils';
	import type { EditorSubtitleItem, EditorTimelineClip, EditorTrackKind } from '$lib/editor/types';
	import { t } from '$lib/i18n.svelte';

	interface Props {
		editor: EditorStore;
	}

	let { editor }: Props = $props();

	// ── source constants ────────────────────────────────────────────────

	const WAVEFORM_HEIGHTS = [
		8, 16, 11, 20, 14, 18, 9, 15, 19, 12, 17, 10, 16, 13, 21, 12, 18, 9, 15, 11,
	];
	const HEADER_COL_PX = 184;
	const TIMELINE_PAD_LEFT = 14;
	/** Ruler playhead head offset (source `usePlayheadPosition(…, TIMELINE_PAD_LEFT)`). */
	const RULER_HEAD_OFFSET = TIMELINE_PAD_LEFT;
	/** Needle line offset (source `usePlayheadPosition(…, HEADER_COL_PX + TIMELINE_PAD_LEFT)`). */
	const PLAYHEAD_LINE_OFFSET = HEADER_COL_PX + TIMELINE_PAD_LEFT;

	/** Calliope: opentv's hardcoded zh filter chips became i18n lookups. */
	const FILTER_LABEL_KEYS: Record<string, string> = {
		cinema: 'editor.filter.cinema',
		noir: 'editor.filter.noir',
		warm: 'editor.filter.warm',
		cool: 'editor.filter.cool',
		vivid: 'editor.filter.vivid',
	};
	const TRANSITION_LABEL_KEYS: Record<string, string> = {
		fade: 'editor.transition.fade',
		dissolve: 'editor.transition.dissolve',
		wipeleft: 'editor.transition.wipeleft',
		wiperight: 'editor.transition.wiperight',
		slideleft: 'editor.transition.slideleft',
	};

	// Right-click menu on a video clip (Upscale with RTX VSR / duplicate / delete).
	let clipMenu = $state<{ clipId: string; x: number; y: number } | null>(null);

	function openClipMenu(event: MouseEvent, clip: EditorTimelineClip): void {
		if (clip.kind !== 'video') return;
		event.preventDefault();
		event.stopPropagation();
		editor.selectClip(clip.id);
		clipMenu = {
			clipId: clip.id,
			x: Math.min(event.clientX, window.innerWidth - 220),
			y: Math.min(event.clientY, window.innerHeight - 140),
		};
	}

	function closeClipMenu(): void {
		clipMenu = null;
	}

	// ── element refs ────────────────────────────────────────────────────

	let scrollEl: HTMLDivElement | null = null;
	let rulerLaneEl: HTMLDivElement | null = null;
	let playheadHeadEl: HTMLDivElement | null = null;
	let playheadLineEl: HTMLDivElement | null = null;

	// ── local ui state ──────────────────────────────────────────────────

	let viewportWidth = $state(0);
	/** The initial auto-fit runs once, when content first exists (source `didInitialFitRef`). */
	let didInitialFit = false;
	/** Zoom anchor consumed right after `editor.pxPerSec` changes (source `pendingAnchorRef`). */
	let pendingAnchor: { sec: number; viewportX: number } | null = null;

	// ── derived document views ──────────────────────────────────────────

	const timeline = $derived(editor.timeline);
	const contentDuration = $derived(computeTimelineDuration(timeline));
	const actualContentEnd = $derived(computeActualContentEndSec(timeline));
	const rulerDuration = $derived(Math.max(contentDuration + 4, 12));
	const availLaneWidth = $derived(Math.max(360, (viewportWidth || 800) - HEADER_COL_PX));
	const trackWidthPx = $derived(
		Math.max(availLaneWidth, Math.ceil(rulerDuration * editor.pxPerSec) + TIMELINE_PAD_LEFT + 64),
	);

	const videoClips = $derived(
		timeline.clips.filter((c) => c.track === 'video').sort((a, b) => a.startSec - b.startSec),
	);
	const voClips = $derived(
		timeline.clips.filter((c) => c.track === 'audio-vo').sort((a, b) => a.startSec - b.startSec),
	);
	const bgmSfxClips = $derived(
		timeline.clips
			.filter((c) => c.track === 'audio-bgm' || c.track === 'audio-sfx')
			.sort((a, b) => a.startSec - b.startSec),
	);
	const subtitles = $derived([...timeline.subtitles].sort((a, b) => a.startSec - b.startSec));

	const selectedClip = $derived(editor.selectedClip);
	const selectedSubtitle = $derived(editor.selectedSubtitle);
	const canSplit = $derived(Boolean(editor.splittableAtPlayhead));
	/** Calliope: the T1 eye is bound to the subtitle MODE ('off' hides), not just burn. */
	const subtitleTrackOn = $derived(editor.subtitleMode !== 'off');

	// ── track header labels ─────────────────────────────────────────────

	const videoMuteLabel = $derived(
		isTrackMuted(['video']) ? t('editor.unmuteTrack') : t('editor.muteTrack'),
	);
	const voMuteLabel = $derived(
		isTrackMuted(['audio-vo']) ? t('editor.unmuteTrack') : t('editor.muteTrack'),
	);
	const bgmMuteLabel = $derived(
		isTrackMuted(['audio-bgm', 'audio-sfx']) ? t('editor.unmuteTrack') : t('editor.muteTrack'),
	);
	const subtitleEyeLabel = $derived(
		subtitleTrackOn ? t('editor.hideSubtitles') : t('editor.showSubtitles'),
	);

	// ── dynamic ruler ticks across the full track width ─────────────────

	const ruler = $derived.by(() => {
		const pps = editor.pxPerSec;
		const { majorSec, minorDivisions } = computeRulerTickStep(pps);
		const maxTickSec = Math.max(rulerDuration, (trackWidthPx - TIMELINE_PAD_LEFT) / pps);
		const totalMajorTicks = Math.ceil(maxTickSec / majorSec);
		const ticks: number[] = [];
		const subTicks: number[] = [];
		for (let i = 0; i <= totalMajorTicks; i += 1) {
			const sec = roundSec(i * majorSec);
			ticks.push(sec);
			if (i < totalMajorTicks) {
				for (let m = 1; m < minorDivisions; m += 1) {
					const subSec = roundSec(sec + (majorSec * m) / minorDivisions);
					if (subSec <= maxTickSec) {
						subTicks.push(subSec);
					}
				}
			}
		}
		return { ticks, subTicks, majorSec };
	});

	// ── render helpers ──────────────────────────────────────────────────

	function isMissing(clip: EditorTimelineClip): boolean {
		// Calliope: opentv flags by clip id; here the probe reports missing asset paths.
		return editor.missingSources.includes(clip.assetPath);
	}

	function clipLabel(clip: EditorTimelineClip): string {
		return isMissing(clip)
			? `${t('editor.missingClip')} · ${clip.label} (${clip.assetPath})`
			: clip.label;
	}

	/** Calliope: opentv's MediaThumbnail resolved thumbnails through its API —
	 * here `clip.thumbnailUrl` wins, else the media URL (`#t=0.1` poster frame
	 * for videos). */
	function clipThumbSrc(clip: EditorTimelineClip): string | null {
		if (clip.thumbnailUrl) return clip.thumbnailUrl;
		const url = assetUrl(clip.assetPath);
		if (!url) return null;
		return clip.kind === 'video' ? `${url}#t=0.1` : url;
	}

	function roleLabel(track: EditorTrackKind): string {
		if (track === 'audio-bgm') return t('editor.role.bgm');
		if (track === 'audio-sfx') return t('editor.role.sfx');
		return t('editor.role.voice');
	}

	function isTrackMuted(tracks: EditorTrackKind[]): boolean {
		const matching = editor.timeline.clips.filter((c) => tracks.includes(c.track));
		return matching.length > 0 && matching.every((c) => c.muted === true);
	}

	// ── snapping (10px → seconds threshold) ─────────────────────────────

	function collectSnapTargets(excludeId?: string): number[] {
		const pts = new Set<number>([0, editor.playhead]);
		for (const c of editor.timeline.clips) {
			if (c.id === excludeId) continue;
			pts.add(c.startSec);
			pts.add(roundSec(c.startSec + c.durationSec));
		}
		for (const s of editor.timeline.subtitles) {
			if (s.id === excludeId) continue;
			pts.add(s.startSec);
			pts.add(s.endSec);
		}
		return Array.from(pts);
	}

	function applySnap(sec: number, excludeId?: string): number {
		if (!editor.snapEnabled) return Math.max(0, roundSec(sec));
		const thresholdSec = 10 / editor.pxPerSec;
		const targets = collectSnapTargets(excludeId);
		let best = sec;
		let bestDist = thresholdSec;
		for (const target of targets) {
			const d = Math.abs(sec - target);
			if (d <= bestDist) {
				best = target;
				bestDist = d;
			}
		}
		return Math.max(0, roundSec(best));
	}

	// ── zoom ────────────────────────────────────────────────────────────

	function zoomTo(nextPxPerSec: number, anchorClientX?: number): void {
		const prevPx = editor.pxPerSec;
		const clamped = clampNum(
			Math.round(nextPxPerSec * 10) / 10,
			MIN_TIMELINE_PX_PER_SEC,
			MAX_TIMELINE_PX_PER_SEC,
		);
		const scroller = scrollEl;
		if (scroller) {
			const rect = scroller.getBoundingClientRect();
			const laneViewportW = Math.max(100, scroller.clientWidth - HEADER_COL_PX);
			let viewportX: number;
			if (anchorClientX !== undefined) {
				viewportX = clampNum(anchorClientX - rect.left - HEADER_COL_PX, 0, laneViewportW);
			} else {
				const playheadViewportX =
					editor.playhead * prevPx + TIMELINE_PAD_LEFT - scroller.scrollLeft;
				viewportX =
					playheadViewportX >= 0 && playheadViewportX <= laneViewportW
						? playheadViewportX
						: laneViewportW / 2;
			}
			const existingAnchor = pendingAnchor;
			const anchorSec = existingAnchor
				? existingAnchor.sec
				: Math.max(0, (scroller.scrollLeft + viewportX - TIMELINE_PAD_LEFT) / prevPx);
			pendingAnchor = { sec: anchorSec, viewportX };
		}
		editor.pxPerSec = clamped;
	}

	function handleFitAll(): void {
		const scroller = scrollEl;
		const availWidth = scroller
			? Math.max(240, scroller.clientWidth - HEADER_COL_PX - TIMELINE_PAD_LEFT)
			: 720;
		const target = computeFitPxPerSec(actualContentEnd, availWidth);
		pendingAnchor = null;
		editor.pxPerSec = target;
		if (scroller) {
			scroller.scrollLeft = 0;
		}
	}

	// ── effects ─────────────────────────────────────────────────────────

	// Keep the ruler handle and needle in sync without reconciling the clip
	// list: writes `style.left` directly (source `usePlayheadPosition`).
	$effect(() => {
		const pps = editor.pxPerSec;
		const sec = editor.playhead;
		if (playheadHeadEl) {
			playheadHeadEl.style.left = `${RULER_HEAD_OFFSET + Math.round(sec * pps)}px`;
		}
		if (playheadLineEl) {
			playheadLineEl.style.left = `${PLAYHEAD_LINE_OFFSET + Math.round(sec * pps)}px`;
		}
	});

	// Apply the zoom scroll anchor after pxPerSec updates (source useLayoutEffect).
	$effect(() => {
		const pps = editor.pxPerSec;
		const anchor = pendingAnchor;
		const scroller = scrollEl;
		if (!anchor || !scroller) return;
		pendingAnchor = null;
		scroller.scrollLeft = Math.max(0, anchor.sec * pps + TIMELINE_PAD_LEFT - anchor.viewportX);
	});

	// Measure the scroll viewport width (source useEffect + ResizeObserver).
	$effect(() => {
		const scroller = scrollEl;
		if (!scroller) return;
		const updateWidth = () => {
			const w = scroller.clientWidth;
			if (w > 0) {
				viewportWidth = w;
			}
		};
		updateWidth();
		if (typeof ResizeObserver === 'undefined') return;
		const ro = new ResizeObserver(updateWidth);
		ro.observe(scroller);
		return () => ro.disconnect();
	});

	// Auto-fit the initial zoom once content exists (source initial-fit, moved
	// into its own effect so an async document load still fits).
	$effect(() => {
		const doc = editor.timeline;
		if (didInitialFit) return;
		if (doc.clips.length === 0 && doc.subtitles.length === 0) return;
		const w = viewportWidth;
		if (w <= 0) return;
		didInitialFit = true;
		editor.pxPerSec = computeFitPxPerSec(
			computeActualContentEndSec(doc),
			Math.max(240, w - HEADER_COL_PX - TIMELINE_PAD_LEFT),
		);
	});

	// A missing selected clip scrolls into view (source useEffect on selection).
	$effect(() => {
		const selection = editor.selection;
		const missing = editor.missingSources;
		if (selection?.kind !== 'clip') return;
		const clip = editor.timeline.clips.find((c) => c.id === selection.id);
		if (!clip || !missing.includes(clip.assetPath)) return;
		scrollEl
			?.querySelector('.otv-ve-clip.is-selected.is-missing')
			?.scrollIntoView({ block: 'nearest', inline: 'center' });
	});

	// Native non-passive wheel handler: trackpad pinch / Ctrl+Wheel zoom,
	// ruler wheel zoom, Shift/plain wheel horizontal scroll (source useEffect).
	$effect(() => {
		const scroller = scrollEl;
		if (!scroller) return;
		const onWheel = (e: WheelEvent) => {
			if (e.ctrlKey || e.metaKey || e.altKey) {
				e.preventDefault();
				zoomTo(computeZoomedPxPerSec(editor.pxPerSec, e.deltaY), e.clientX);
				return;
			}
			const targetEl = e.target instanceof HTMLElement ? e.target : null;
			if (targetEl?.closest('.otv-ve-ruler-lane')) {
				e.preventDefault();
				const delta = Math.abs(e.deltaY) >= Math.abs(e.deltaX) ? e.deltaY : e.deltaX;
				zoomTo(computeZoomedPxPerSec(editor.pxPerSec, delta), e.clientX);
				return;
			}
			const hasVerticalOverflow = scroller.scrollHeight > scroller.clientHeight + 1;
			if (e.shiftKey || (!hasVerticalOverflow && Math.abs(e.deltaY) > Math.abs(e.deltaX))) {
				e.preventDefault();
				scroller.scrollLeft += e.deltaY;
			}
		};
		scroller.addEventListener('wheel', onWheel, { passive: false });
		return () => scroller.removeEventListener('wheel', onWheel);
	});

	// Keyboard zoom shortcuts: Cmd/Ctrl + =/+, Cmd/Ctrl + -, Cmd/Ctrl + 0.
	$effect(() => {
		const onKeyDown = (e: KeyboardEvent) => {
			if (e.altKey || (!e.metaKey && !e.ctrlKey)) return;
			if (e.target instanceof HTMLElement) {
				const tag = e.target.tagName;
				if (
					tag === 'INPUT' ||
					tag === 'TEXTAREA' ||
					tag === 'SELECT' ||
					e.target.isContentEditable
				) {
					return;
				}
			}
			if (e.key === '=' || e.key === '+') {
				e.preventDefault();
				zoomTo(editor.pxPerSec * 1.25);
			} else if (e.key === '-') {
				e.preventDefault();
				zoomTo(editor.pxPerSec / 1.25);
			} else if (e.key === '0') {
				e.preventDefault();
				handleFitAll();
			}
		};
		window.addEventListener('keydown', onKeyDown);
		return () => window.removeEventListener('keydown', onKeyDown);
	});

	// Close the clip context menu on outside pointerdown / Escape.
	$effect(() => {
		if (!clipMenu) return;
		const onDown = (event: PointerEvent) => {
			const target = event.target as HTMLElement | null;
			if (target?.closest('.ve-clip-menu')) return;
			closeClipMenu();
		};
		const onKey = (event: KeyboardEvent) => {
			if (event.key === 'Escape') closeClipMenu();
		};
		window.addEventListener('pointerdown', onDown, true);
		window.addEventListener('keydown', onKey);
		return () => {
			window.removeEventListener('pointerdown', onDown, true);
			window.removeEventListener('keydown', onKey);
		};
	});

	// ── pointer gestures ────────────────────────────────────────────────

	/** Shared window-listener plumbing for scrub/drag gestures. Calliope adds
	 * `pointercancel` (the source only listened for `pointerup`) so a canceled
	 * pointer cannot strand a live listener. */
	function attachGestureListeners(onMove: (ev: PointerEvent) => void, onEnd: () => void): void {
		const finish = () => {
			window.removeEventListener('pointermove', onMove);
			window.removeEventListener('pointerup', finish);
			window.removeEventListener('pointercancel', finish);
			onEnd();
		};
		window.addEventListener('pointermove', onMove);
		window.addEventListener('pointerup', finish);
		window.addEventListener('pointercancel', finish);
	}

	function seekFromClientX(clientX: number, lane: HTMLElement): void {
		const rect = lane.getBoundingClientRect();
		const x = Math.max(0, clientX - rect.left - TIMELINE_PAD_LEFT);
		const sec = clampNum(
			x / editor.pxPerSec,
			0,
			Math.max(rulerDuration, (trackWidthPx - TIMELINE_PAD_LEFT) / editor.pxPerSec),
		);
		editor.playhead = roundSec(sec);
	}

	function startScrub(event: PointerEvent, lane: HTMLElement, deselect: boolean): void {
		if (deselect) {
			editor.selectClip(null);
		}
		seekFromClientX(event.clientX, lane);
		attachGestureListeners(
			(ev) => seekFromClientX(ev.clientX, lane),
			() => {},
		);
	}

	function handleRulerPointerDown(event: PointerEvent): void {
		if (event.button !== 0) return;
		event.preventDefault();
		const lane = rulerLaneEl ?? (event.currentTarget as HTMLElement);
		startScrub(event, lane, false);
	}

	function handlePlayheadHeadDown(event: PointerEvent): void {
		if (event.button !== 0 || !rulerLaneEl) return;
		event.stopPropagation();
		event.preventDefault();
		startScrub(event, rulerLaneEl, false);
	}

	function handleLanePointerDown(event: PointerEvent): void {
		if (event.button !== 0 || event.target !== event.currentTarget) return;
		event.preventDefault();
		startScrub(event, event.currentTarget as HTMLElement, true);
	}

	// Clip drag & trim — one gesture commits one history entry on pointer-up.
	function startClipDrag(
		event: PointerEvent,
		clip: EditorTimelineClip,
		mode: 'move' | 'trim-left' | 'trim-right',
	): void {
		if (event.button !== 0) return;
		event.stopPropagation();
		event.preventDefault();
		editor.selectClip(clip.id);

		const startX = event.clientX;
		const snapshot = editor.timeline;
		let latestTimeline = snapshot;
		const origStart = clip.startSec;
		const origDur = clip.durationSec;
		const origTrimStart = clip.trimStartSec ?? 0;
		const speed = clampNum(clip.speed ?? 1, 0.5, 2.0);
		const maxSourceDur =
			clip.kind === 'image'
				? 60
				: Math.max(
						origTrimStart + origDur * speed,
						clip.sourceDurationSec ?? origTrimStart + origDur * speed,
					);
		let moved = false;

		const onMove = (ev: PointerEvent) => {
			const dx = ev.clientX - startX;
			if (Math.abs(dx) > 2) moved = true;
			const deltaSec = dx / editor.pxPerSec;

			const updatedClips = snapshot.clips.map((c) => {
				if (c.id !== clip.id) return c;

				if (mode === 'move') {
					const rawStart = Math.max(0, origStart + deltaSec);
					let nextStart = roundSec(rawStart);
					if (editor.snapEnabled) {
						const thresholdSec = 10 / editor.pxPerSec;
						const targets = collectSnapTargets(clip.id);
						let bestDist = thresholdSec;
						for (const target of targets) {
							const startDist = Math.abs(rawStart - target);
							if (startDist <= bestDist) {
								bestDist = startDist;
								nextStart = Math.max(0, roundSec(target));
							}
							const endDist = Math.abs(rawStart + origDur - target);
							if (endDist <= bestDist && target - origDur >= 0) {
								bestDist = endDist;
								nextStart = Math.max(0, roundSec(target - origDur));
							}
						}
					}
					return { ...c, startSec: nextStart };
				}

				if (mode === 'trim-left') {
					const maxShift = origDur - MIN_CLIP_DURATION_SEC;
					const minShift =
						clip.kind === 'image'
							? Math.max(-origStart, -(60 - origDur))
							: Math.max(-origStart, -origTrimStart / speed);
					const clampedDelta = clampNum(deltaSec, minShift, maxShift);
					const snappedStart = applySnap(origStart + clampedDelta, clip.id);
					const finalDelta = clampNum(snappedStart - origStart, minShift, maxShift);
					const nextStart = roundSec(origStart + finalDelta);
					const nextDur = roundSec(origDur - finalDelta);
					const nextTrimStart =
						clip.kind === 'image' ? 0 : roundSec(Math.max(0, origTrimStart + finalDelta * speed));
					return {
						...c,
						startSec: nextStart,
						durationSec: nextDur,
						trimStartSec: nextTrimStart,
					};
				}

				// trim-right
				const maxDurBySource = Math.max(
					MIN_CLIP_DURATION_SEC,
					(maxSourceDur - origTrimStart) / speed,
				);
				const rawEnd =
					origStart + clampNum(origDur + deltaSec, MIN_CLIP_DURATION_SEC, maxDurBySource);
				const snappedEnd = applySnap(rawEnd, clip.id);
				const nextDur = clampNum(
					roundSec(snappedEnd - origStart),
					MIN_CLIP_DURATION_SEC,
					maxDurBySource,
				);
				const nextTrimEnd = roundSec(origTrimStart + nextDur * speed);
				return {
					...c,
					durationSec: nextDur,
					trimEndSec: nextTrimEnd,
				};
			});

			latestTimeline = { ...snapshot, clips: updatedClips };
			editor.setTimeline(latestTimeline, false);
		};

		attachGestureListeners(onMove, () => {
			if (moved) {
				editor.commitSnapshot(snapshot, latestTimeline);
			}
		});
	}

	// Subtitle drag & resize.
	function startSubtitleDrag(
		event: PointerEvent,
		sub: EditorSubtitleItem,
		mode: 'move' | 'resize-left' | 'resize-right',
	): void {
		if (event.button !== 0) return;
		event.stopPropagation();
		event.preventDefault();
		editor.selectSubtitle(sub.id);

		const startX = event.clientX;
		const snapshot = editor.timeline;
		let latestTimeline = snapshot;
		const origStart = sub.startSec;
		const origEnd = sub.endSec;
		const origDur = Math.max(0.3, origEnd - origStart);
		let moved = false;

		const onMove = (ev: PointerEvent) => {
			const dx = ev.clientX - startX;
			if (Math.abs(dx) > 2) moved = true;
			const deltaSec = dx / editor.pxPerSec;

			const updatedSubs = snapshot.subtitles.map((s) => {
				if (s.id !== sub.id) return s;
				if (mode === 'move') {
					const nextStart = applySnap(Math.max(0, origStart + deltaSec), sub.id);
					return {
						...s,
						startSec: nextStart,
						endSec: roundSec(nextStart + origDur),
					};
				}
				if (mode === 'resize-left') {
					const nextStart = applySnap(clampNum(origStart + deltaSec, 0, origEnd - 0.3), sub.id);
					return {
						...s,
						startSec: Math.min(nextStart, roundSec(origEnd - 0.3)),
					};
				}
				const nextEnd = applySnap(Math.max(origStart + 0.3, origEnd + deltaSec), sub.id);
				return { ...s, endSec: Math.max(roundSec(origStart + 0.3), nextEnd) };
			});

			latestTimeline = { ...snapshot, subtitles: updatedSubs };
			editor.setTimeline(latestTimeline, false);
		};

		attachGestureListeners(onMove, () => {
			if (moved) {
				editor.commitSnapshot(snapshot, latestTimeline);
			}
		});
	}

	function selectClipByKey(event: KeyboardEvent, id: string): void {
		if (event.key === 'Enter' || event.key === ' ') {
			event.preventDefault();
			editor.selectClip(id);
		}
	}

	function selectSubtitleByKey(event: KeyboardEvent, id: string): void {
		if (event.key === 'Enter' || event.key === ' ') {
			event.preventDefault();
			editor.selectSubtitle(id);
		}
	}

	function seekToStart(event: MouseEvent, sec: number): void {
		event.stopPropagation();
		editor.playhead = roundSec(sec);
	}
</script>

{#snippet audioClip(clip: EditorTimelineClip)}
	{@const widthPx = Math.max(28, Math.round(clip.durationSec * editor.pxPerSec))}
	{@const leftPx = TIMELINE_PAD_LEFT + Math.round(clip.startSec * editor.pxPerSec)}
	{@const volPct = Math.round((clip.volume ?? 1) * 100)}
	<div
		role="button"
		tabindex="0"
		class="otv-ve-clip otv-ve-clip-audio"
		class:is-missing={isMissing(clip)}
		class:is-bgm={clip.track === 'audio-bgm'}
		class:is-sfx={clip.track === 'audio-sfx'}
		class:is-muted={clip.muted === true}
		class:is-compact={widthPx < 72}
		class:is-selected={selectedClip?.id === clip.id}
		style:left="{leftPx}px"
		style:width="{widthPx}px"
		onpointerdown={(e) => startClipDrag(e, clip, 'move')}
		ondblclick={(e) => seekToStart(e, clip.startSec)}
		onkeydown={(e) => selectClipByKey(e, clip.id)}
		title="{clipLabel(clip)} ({clip.durationSec.toFixed(1)}s)"
	>
		<div
			class="otv-ve-trim-handle is-left"
			aria-hidden="true"
			onpointerdown={(e) => startClipDrag(e, clip, 'trim-left')}
		></div>

		<div class="otv-ve-clip-body">
			<div class="otv-ve-audio-head">
				<span class="otv-ve-clip-tag">{roleLabel(clip.track)}</span>
				<span class="otv-ve-clip-title">{clipLabel(clip)}</span>
				<span class="otv-ve-clip-meta">
					{clip.muted ? t('editor.muted') : `${volPct}%`}
				</span>
			</div>
			<svg
				class="otv-ve-waveform-svg"
				viewBox="0 0 {WAVEFORM_HEIGHTS.length * 6} 24"
				preserveAspectRatio="none"
				aria-hidden="true"
			>
				{#each WAVEFORM_HEIGHTS as h, i (i)}
					<rect x={i * 6 + 1} y={(24 - h) / 2} width={3} height={h} rx={1.5} fill="currentColor" />
				{/each}
			</svg>
		</div>

		<div
			class="otv-ve-trim-handle is-right"
			aria-hidden="true"
			onpointerdown={(e) => startClipDrag(e, clip, 'trim-right')}
		></div>
	</div>
{/snippet}

<div class="otv-ve-timeline">
	<!-- Timeline Toolbar -->
	<div class="otv-ve-tl-toolbar">
		<div class="otv-ve-tl-tools">
			<Button
				variant="ghost"
				size="sm"
				disabled={!canSplit}
				title={t('editor.split')}
				onclick={() => editor.splitAtPlayhead()}
			>
				<Icon name="scissors" size={13} />
				<span class="otv-ve-tool-label">{t('editor.split')}</span>
			</Button>
			<Button
				variant="ghost"
				size="sm"
				disabled={!selectedClip && !selectedSubtitle}
				title={t('editor.duplicate')}
				onclick={() => editor.duplicateSelection()}
			>
				<Icon name="copy" size={13} />
				<span class="otv-ve-tool-label">{t('editor.duplicate')}</span>
			</Button>
			<Button
				variant="ghost"
				size="sm"
				disabled={!selectedClip && !selectedSubtitle}
				title={t('editor.delete')}
				onclick={() => editor.deleteSelection()}
			>
				<Icon name="trash" size={13} />
				<span class="otv-ve-tool-label">{t('editor.delete')}</span>
			</Button>
			<span class="otv-ve-tl-divider" aria-hidden="true"></span>
			<Button
				variant="ghost"
				size="sm"
				disabled={videoClips.length < 2}
				title={t('editor.closeGaps')}
				onclick={() => editor.closeGaps()}
			>
				<Icon name="link" size={13} />
				<span class="otv-ve-tool-label">{t('editor.closeGaps')}</span>
			</Button>
			<Button
				variant="ghost"
				size="sm"
				title={t('editor.addSubtitle')}
				onclick={() => editor.addSubtitle()}
			>
				<Icon name="subtitles" size={13} />
				<span class="otv-ve-tool-label">{t('editor.addSubtitle')}</span>
			</Button>
			<span class="otv-ve-tl-divider" aria-hidden="true"></span>
			<button
				type="button"
				class="otv-ve-tb-btn"
				disabled={!editor.canUndo}
				aria-label={t('editor.undo')}
				title={t('editor.undo')}
				onclick={() => editor.undo()}
			>
				<Icon name="undo" size={13} />
			</button>
			<button
				type="button"
				class="otv-ve-tb-btn"
				disabled={!editor.canRedo}
				aria-label={t('editor.redo')}
				title={t('editor.redo')}
				onclick={() => editor.redo()}
			>
				<Icon name="redo" size={13} />
			</button>
		</div>

		<div class="otv-ve-tl-tools">
			<button
				type="button"
				class="otv-ve-tb-btn"
				aria-pressed={editor.snapEnabled}
				title={t('editor.snap')}
				onclick={() => (editor.snapEnabled = !editor.snapEnabled)}
			>
				<Icon name="magnet" size={13} />
				<span class="otv-ve-tool-label">{t('editor.snap')}</span>
			</button>
			<span class="otv-ve-tl-divider" aria-hidden="true"></span>
			<div class="otv-ve-zoom-box">
				<span class="otv-ve-zoom-label">{t('editor.zoom')}</span>
				<button
					type="button"
					class="otv-ve-tb-btn"
					disabled={editor.pxPerSec <= MIN_TIMELINE_PX_PER_SEC + 0.1}
					aria-label={t('editor.zoomOut')}
					title={t('editor.zoomOut')}
					onclick={() => zoomTo(editor.pxPerSec / 1.35)}
				>
					<Icon name="zoom-out" size={13} />
				</button>
				<div class="otv-ve-zoom-slider">
					<Slider
						label={t('editor.zoom')}
						value={pxPerSecToZoomSlider(editor.pxPerSec)}
						min={0}
						max={100}
						step={1}
						oninput={(next) => zoomTo(zoomSliderToPxPerSec(next))}
						onchange={(next) => zoomTo(zoomSliderToPxPerSec(next))}
					/>
				</div>
				<button
					type="button"
					class="otv-ve-tb-btn"
					disabled={editor.pxPerSec >= MAX_TIMELINE_PX_PER_SEC - 0.1}
					aria-label={t('editor.zoomIn')}
					title={t('editor.zoomIn')}
					onclick={() => zoomTo(editor.pxPerSec * 1.35)}
				>
					<Icon name="zoom-in" size={13} />
				</button>
				<Button variant="ghost" size="sm" title={t('editor.fit')} onclick={handleFitAll}>
					<Icon name="maximize" size={12} />
					<span class="otv-ve-tool-label">{t('editor.fit')}</span>
				</Button>
			</div>
		</div>
	</div>

	<!-- Scrollable Multitrack Canvas -->
	<div class="otv-ve-tl-scroll" bind:this={scrollEl}>
		<div class="otv-ve-tl-grid" style:min-width="{HEADER_COL_PX + trackWidthPx}px">
			<!-- Ruler Row -->
			<div class="otv-ve-tl-row is-ruler">
				<div class="otv-ve-track-header is-ruler">
					<span>{t('editor.rulerTimecode')}</span>
					<span class="otv-ve-pill-badge is-neutral">{actualContentEnd.toFixed(1)}s</span>
				</div>
				<!-- svelte-ignore a11y_no_static_element_interactions -->
				<div
					role="presentation"
					class="otv-ve-ruler-lane"
					style:width="{trackWidthPx}px"
					bind:this={rulerLaneEl}
					onpointerdown={handleRulerPointerDown}
				>
					{#each ruler.subTicks as subSec (subSec)}
						<div
							class="otv-ve-ruler-subtick"
							style:left="{TIMELINE_PAD_LEFT + Math.round(subSec * editor.pxPerSec)}px"
						></div>
					{/each}
					{#each ruler.ticks as sec (sec)}
						<div
							class="otv-ve-ruler-tick"
							style:left="{TIMELINE_PAD_LEFT + Math.round(sec * editor.pxPerSec)}px"
						>
							<span>{formatRulerTime(sec, ruler.majorSec)}</span>
						</div>
					{/each}
					<!-- svelte-ignore a11y_no_static_element_interactions -->
					<div
						role="presentation"
						class="otv-ve-playhead-head"
						bind:this={playheadHeadEl}
						onpointerdown={handlePlayheadHeadDown}
						title={t('editor.dragPlayhead')}
					></div>
				</div>
			</div>

			<!-- Track 1: V1 视频轨 -->
			<div class="otv-ve-tl-row is-video">
				<div class="otv-ve-track-header">
					<div class="otv-ve-track-title">
						<Icon name="film" size={13} />
						<span>{t('editor.trackVideo')}</span>
					</div>
					<div class="otv-ve-track-actions">
						<button
							type="button"
							class="otv-ve-tb-btn"
							aria-pressed={isTrackMuted(['video'])}
							aria-label={videoMuteLabel}
							title={videoMuteLabel}
							onclick={() => editor.setTrackMute(['video'])}
						>
							<Icon name={isTrackMuted(['video']) ? 'volume-mute' : 'volume'} size={12} />
						</button>
						<button
							type="button"
							class="otv-ve-tb-btn"
							aria-label={t('editor.add')}
							title={t('editor.add')}
							onclick={() => editor.requestAddMedia('video')}
						>
							<Icon name="plus" size={12} />
						</button>
					</div>
				</div>

				<!-- svelte-ignore a11y_no_static_element_interactions -->
				<div
					role="presentation"
					class="otv-ve-track-lane is-video"
					style:width="{trackWidthPx}px"
					onpointerdown={handleLanePointerDown}
				>
					{#each videoClips as clip (clip.id)}
						{@const widthPx = Math.max(32, Math.round(clip.durationSec * editor.pxPerSec))}
						{@const leftPx = TIMELINE_PAD_LEFT + Math.round(clip.startSec * editor.pxPerSec)}
						{@const thumbSrc = clipThumbSrc(clip)}
						{@const filterTag =
							clip.filterPreset && clip.filterPreset !== 'none'
								? t(FILTER_LABEL_KEYS[clip.filterPreset] ?? clip.filterPreset)
								: ''}
						{@const transTag =
							clip.transitionIn && clip.transitionIn !== 'none'
								? t(TRANSITION_LABEL_KEYS[clip.transitionIn] ?? clip.transitionIn)
								: ''}
						<div
							role="button"
							tabindex="0"
							class="otv-ve-clip otv-ve-clip-video"
							class:is-missing={isMissing(clip)}
							class:is-muted={clip.muted === true}
							class:is-compact={widthPx < 72}
							class:is-selected={selectedClip?.id === clip.id}
							style:left="{leftPx}px"
							style:width="{widthPx}px"
							onpointerdown={(e) => startClipDrag(e, clip, 'move')}
							oncontextmenu={(e) => openClipMenu(e, clip)}
							ondblclick={(e) => seekToStart(e, clip.startSec)}
							onkeydown={(e) => selectClipByKey(e, clip.id)}
							title="{clipLabel(clip)} · {clip.durationSec.toFixed(1)}s"
						>
							<div
								class="otv-ve-trim-handle is-left"
								aria-hidden="true"
								onpointerdown={(e) => startClipDrag(e, clip, 'trim-left')}
							></div>

							{#if transTag}
								<span class="otv-ve-clip-trans-chip" title={transTag}>{transTag}</span>
							{/if}

							<div class="otv-ve-clip-body">
								<div class="otv-ve-clip-thumb">
									{#if thumbSrc && clip.kind === 'image'}
										<img src={thumbSrc} alt="" draggable="false" />
									{:else if thumbSrc && clip.kind === 'video' && widthPx >= 64}
										<video src={thumbSrc} muted playsinline preload="metadata"></video>
									{:else}
										<Icon name={clip.kind === 'image' ? 'image' : 'film'} size={13} />
									{/if}
								</div>
								<div class="otv-ve-clip-info">
									<span class="otv-ve-clip-title">{clipLabel(clip)}</span>
									<div class="otv-ve-clip-badges">
										<span class="otv-ve-clip-badge">{clip.durationSec.toFixed(1)}s</span>
										{#if clip.speed && clip.speed !== 1}
											<span class="otv-ve-clip-badge is-accent">{clip.speed}x</span>
										{/if}
										{#if filterTag}
											<span class="otv-ve-clip-badge is-filter">{filterTag}</span>
										{/if}
									</div>
								</div>
							</div>

							<div
								class="otv-ve-trim-handle is-right"
								aria-hidden="true"
								onpointerdown={(e) => startClipDrag(e, clip, 'trim-right')}
							></div>
						</div>
					{/each}
				</div>
			</div>

			<!-- Track 2: T1 字幕轨 -->
			<div class="otv-ve-tl-row is-subtitle">
				<div class="otv-ve-track-header">
					<div class="otv-ve-track-title">
						<Icon name="subtitles" size={13} />
						<span>{t('editor.trackSubtitles')}</span>
					</div>
					<div class="otv-ve-track-actions">
						<button
							type="button"
							class="otv-ve-tb-btn"
							aria-label={subtitleEyeLabel}
							aria-pressed={subtitleTrackOn}
							title={subtitleEyeLabel}
							onclick={() => editor.setSubtitleMode(subtitleTrackOn ? 'off' : 'burn')}
						>
							<Icon name={subtitleTrackOn ? 'eye' : 'eye-off'} size={12} />
						</button>
						<button
							type="button"
							class="otv-ve-tb-btn"
							aria-label={t('editor.addSubtitle')}
							title={t('editor.addSubtitle')}
							onclick={() => editor.addSubtitle()}
						>
							<Icon name="plus" size={12} />
						</button>
					</div>
				</div>

				<!-- svelte-ignore a11y_no_static_element_interactions -->
				<div
					role="presentation"
					class="otv-ve-track-lane is-subtitle"
					style:width="{trackWidthPx}px"
					onpointerdown={handleLanePointerDown}
				>
					{#each subtitles as sub (sub.id)}
						{@const dur = Math.max(0.3, sub.endSec - sub.startSec)}
						{@const leftPx = TIMELINE_PAD_LEFT + Math.round(sub.startSec * editor.pxPerSec)}
						{@const widthPx = Math.max(28, Math.round(dur * editor.pxPerSec))}
						<div
							role="button"
							tabindex="0"
							class="otv-ve-clip otv-ve-clip-subtitle"
							class:is-muted={!subtitleTrackOn}
							class:is-compact={widthPx < 72}
							class:is-selected={selectedSubtitle?.id === sub.id}
							style:left="{leftPx}px"
							style:width="{widthPx}px"
							onpointerdown={(e) => startSubtitleDrag(e, sub, 'move')}
							ondblclick={(e) => seekToStart(e, sub.startSec)}
							onkeydown={(e) => selectSubtitleByKey(e, sub.id)}
							title={sub.text}
						>
							<div
								class="otv-ve-trim-handle is-left"
								aria-hidden="true"
								onpointerdown={(e) => startSubtitleDrag(e, sub, 'resize-left')}
							></div>
							<div class="otv-ve-clip-body">
								<span class="otv-ve-clip-title">
									{sub.text.trim() || t('editor.emptySubtitle')}
								</span>
								<span class="otv-ve-clip-meta">{dur.toFixed(1)}s</span>
							</div>
							<div
								class="otv-ve-trim-handle is-right"
								aria-hidden="true"
								onpointerdown={(e) => startSubtitleDrag(e, sub, 'resize-right')}
							></div>
						</div>
					{/each}
				</div>
			</div>

			<!-- Track 3: A1 配音轨 -->
			<div class="otv-ve-tl-row is-audio">
				<div class="otv-ve-track-header">
					<div class="otv-ve-track-title">
						<Icon name="activity" size={13} />
						<span>{t('editor.trackVoiceover')}</span>
					</div>
					<div class="otv-ve-track-actions">
						<button
							type="button"
							class="otv-ve-tb-btn"
							aria-pressed={isTrackMuted(['audio-vo'])}
							aria-label={voMuteLabel}
							title={voMuteLabel}
							onclick={() => editor.setTrackMute(['audio-vo'])}
						>
							<Icon name={isTrackMuted(['audio-vo']) ? 'volume-mute' : 'volume'} size={12} />
						</button>
						<button
							type="button"
							class="otv-ve-tb-btn"
							aria-label={t('editor.add')}
							title={t('editor.add')}
							onclick={() => editor.requestAddMedia('audio-vo')}
						>
							<Icon name="plus" size={12} />
						</button>
					</div>
				</div>

				<!-- svelte-ignore a11y_no_static_element_interactions -->
				<div
					role="presentation"
					class="otv-ve-track-lane is-audio"
					style:width="{trackWidthPx}px"
					onpointerdown={handleLanePointerDown}
				>
					{#each voClips as clip (clip.id)}
						{@render audioClip(clip)}
					{/each}
				</div>
			</div>

			<!-- Track 4: A2 配乐/音效轨 -->
			<div class="otv-ve-tl-row is-audio">
				<div class="otv-ve-track-header">
					<div class="otv-ve-track-title">
						<Icon name="music" size={13} />
						<span>{t('editor.trackBgmSfx')}</span>
					</div>
					<div class="otv-ve-track-actions">
						<button
							type="button"
							class="otv-ve-tb-btn"
							aria-pressed={isTrackMuted(['audio-bgm', 'audio-sfx'])}
							aria-label={bgmMuteLabel}
							title={bgmMuteLabel}
							onclick={() => editor.setTrackMute(['audio-bgm', 'audio-sfx'])}
						>
							<Icon
								name={isTrackMuted(['audio-bgm', 'audio-sfx']) ? 'volume-mute' : 'volume'}
								size={12}
							/>
						</button>
						<button
							type="button"
							class="otv-ve-tb-btn"
							aria-label={t('editor.add')}
							title={t('editor.add')}
							onclick={() => editor.requestAddMedia('audio-bgm')}
						>
							<Icon name="plus" size={12} />
						</button>
					</div>
				</div>

				<!-- svelte-ignore a11y_no_static_element_interactions -->
				<div
					role="presentation"
					class="otv-ve-track-lane is-audio"
					style:width="{trackWidthPx}px"
					onpointerdown={handleLanePointerDown}
				>
					{#each bgmSfxClips as clip (clip.id)}
						{@render audioClip(clip)}
					{/each}
				</div>
			</div>

			<!-- Global Playhead Needle Line -->
			<div class="otv-ve-playhead-line" bind:this={playheadLineEl} aria-hidden="true"></div>
		</div>
	</div>

	{#if clipMenu}
		<div
			class="ve-clip-menu"
			role="menu"
			data-testid="clip-context-menu"
			style:left="{clipMenu.x}px"
			style:top="{clipMenu.y}px"
		>
			<button
				type="button"
				role="menuitem"
				data-testid="clip-menu-upscale"
				onclick={() => {
					const id = clipMenu?.clipId;
					closeClipMenu();
					if (id) editor.openUpscale(id);
				}}
			>
				<Icon name="sparkle" size={13} />
				<span>{t('editor.upscale.menu')}</span>
			</button>
			<button
				type="button"
				role="menuitem"
				onclick={() => {
					const id = clipMenu?.clipId;
					closeClipMenu();
					if (id) {
						editor.selectClip(id);
						editor.duplicateSelection();
					}
				}}
			>
				<Icon name="copy" size={13} />
				<span>{t('editor.duplicate')}</span>
			</button>
			<button
				type="button"
				role="menuitem"
				onclick={() => {
					const id = clipMenu?.clipId;
					closeClipMenu();
					if (id) {
						editor.selectClip(id);
						editor.deleteSelection();
					}
				}}
			>
				<Icon name="trash" size={13} />
				<span>{t('editor.delete')}</span>
			</button>
		</div>
	{/if}
</div>

<style>
	/* open-design-ui IconButton replacement (the ported stylesheet ships no
	   icon-button rule): ghost pill sized to sit next to the toolbar buttons,
	   pressed state carried by aria-pressed. */
	.otv-ve-tb-btn {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: var(--od-space-4);
		height: 24px;
		min-width: 24px;
		padding: 0 var(--od-space-6);
		border: none;
		border-radius: var(--otv-radius-xs);
		background: transparent;
		color: var(--otv-text-2);
		cursor: pointer;
		font-family: inherit;
		font-size: var(--od-text-xs);
		white-space: nowrap;
		transition:
			background 120ms ease,
			color 120ms ease;
	}

	.otv-ve-tb-btn:hover:not(:disabled) {
		background: var(--otv-nav-hover);
		color: var(--otv-text-1);
	}

	.otv-ve-tb-btn:focus-visible {
		outline: 2px solid var(--otv-focus);
		outline-offset: 1px;
	}

	.otv-ve-tb-btn:disabled {
		opacity: 0.4;
		cursor: not-allowed;
	}

	.otv-ve-tb-btn[aria-pressed='true'] {
		background: color-mix(in srgb, var(--otv-accent) 14%, transparent);
		color: var(--otv-accent);
	}

	.ve-clip-menu {
		position: fixed;
		z-index: 300;
		min-width: 208px;
		display: flex;
		flex-direction: column;
		padding: 4px;
		background: var(--bg-elevated);
		border: 1px solid var(--border);
		border-radius: 10px;
		box-shadow: 0 14px 36px rgba(0, 0, 0, 0.45);
	}
	.ve-clip-menu button {
		display: flex;
		align-items: center;
		gap: 8px;
		width: 100%;
		height: auto;
		padding: 7px 10px;
		border: 0;
		border-radius: 7px;
		background: transparent;
		color: var(--text-primary);
		font: inherit;
		font-size: 12.5px;
		text-align: left;
		cursor: pointer;
	}
	.ve-clip-menu button:hover {
		background: var(--bg-surface);
	}
</style>

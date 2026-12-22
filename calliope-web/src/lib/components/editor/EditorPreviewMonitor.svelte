<!--
	Ported from nexu-io/opentv web/src/components/workbenches/videoeditor/EditorPreviewMonitor.tsx (Apache-2.0).
-->
<script lang="ts">
	/**
	 * The preview monitor: the stage frame (active + outgoing transition layers,
	 * subtitle overlay, format badge), the RAF playback clock that drives
	 * `editor.playhead`, per-frame media sync (drift correction, the
	 * autoplay-mute fallback, media failover with Retry), and the transport bar.
	 *
	 * React → Svelte mapping: the zustand `playhead` store became the shared
	 * `editor` store — the RAF clock writes `editor.playhead` each frame and the
	 * per-frame sync `$effect` reads it; open-design-ui's IconButton became a
	 * plain `otv-ve-tb-btn` button styled in the scoped block below; the media
	 * candidates lose opentv's cross-project resolution (a clip's media is its
	 * own asset path, then its thumbnail — Calliope).
	 */
	import { assetUrl } from '$lib/api';
	import Button from '$lib/components/ui/Button.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import type { EditorStore } from '$lib/editor/editorStore.svelte';
	import { subtitleInk } from '$lib/editor/subtitleInk';
	import {
		clampNum,
		computeActualContentEndSec,
		computeClipTargetTime,
		findActiveClipsAtTime,
		formatTimecode,
		getPreviewCssFilter,
		parseAspectNumeric,
	} from '$lib/editor/timelineUtils';
	import type { EditorTimelineClip } from '$lib/editor/types';
	import { t } from '$lib/i18n.svelte';
	import type { Action } from 'svelte/action';

	interface Props {
		editor: EditorStore;
	}

	let { editor }: Props = $props();

	// The timeline rounds to milliseconds. Even a small drag can cross a frame boundary.
	const SEEK_EPSILON_SEC = 0.001;

	// ── element refs / local ui state ───────────────────────────────────────

	let monitorEl: HTMLDivElement | null = $state(null);
	let activeVideoEl: HTMLVideoElement | null = $state(null);
	let outgoingVideoEl: HTMLVideoElement | null = $state(null);
	/** Audio elements per timeline-clip id (source `audioRefsMap`). */
	const audioEls = new Map<string, HTMLAudioElement>();
	/** Set when the browser blocked unmuted autoplay: the clip resumes muted. */
	let autoplayMuted = false;
	let isFullscreen = $state(false);
	let mediaFailState = $state<{ key: string; count: number }>({ key: '', count: 0 });

	const attachAudio: Action<HTMLAudioElement, string> = (node, id) => {
		audioEls.set(id, node);
		return {
			destroy() {
				if (audioEls.get(id) === node) audioEls.delete(id);
			},
		};
	};

	// ── derived document views ──────────────────────────────────────────────

	const timeline = $derived(editor.timeline);
	const totalDuration = $derived(computeActualContentEndSec(timeline));
	const snapshot = $derived(findActiveClipsAtTime(timeline, editor.playhead));
	/** Every non-video clip; inactive ones are paused each frame (source behavior). */
	const audioClips = $derived(timeline.clips.filter((c) => c.track !== 'video'));

	const activeClip = $derived(snapshot.video.activeClip);
	const outgoingClip = $derived(snapshot.video.outgoingClip);

	/** The asset itself first, then the thumbnail; deduped, empties removed
	 * (opentv `resolveTimelineClipMediaCandidates`, without cross-project refs). */
	function mediaCandidates(clip: EditorTimelineClip): string[] {
		const urls = [assetUrl(clip.assetPath), clip.thumbnailUrl ?? null];
		return [...new Set(urls.filter((url): url is string => Boolean(url)))];
	}

	const activeCandidates = $derived(activeClip ? mediaCandidates(activeClip) : []);
	const activeMediaKey = $derived(activeClip ? `${activeClip.id}:${activeCandidates.join('|')}` : '');
	const activeFailCount = $derived(
		mediaFailState.key === activeMediaKey ? mediaFailState.count : 0,
	);
	const activeUrl = $derived(activeCandidates[activeFailCount] ?? '');
	const activeMediaExhausted = $derived(
		Boolean(activeClip && activeFailCount >= activeCandidates.length),
	);
	const outgoingUrl = $derived(outgoingClip ? (mediaCandidates(outgoingClip)[0] ?? '') : '');

	const aspectNumeric = $derived(parseAspectNumeric(timeline.aspectRatio));

	/** opentv `getTransitionLayerStyle`, verbatim — rendered as a CSS string. */
	function transitionLayerStyle(
		transitionType: string,
		progress: number,
		isIncoming: boolean,
	): string {
		const p = clampNum(progress, 0, 1);
		if (transitionType === 'fade') {
			if (isIncoming) return p < 0.5 ? 'opacity: 0' : `opacity: ${(p - 0.5) * 2}`;
			return p < 0.5 ? `opacity: ${1 - p * 2}` : 'opacity: 0';
		}
		if (transitionType === 'dissolve') return `opacity: ${isIncoming ? p : 1 - p}`;
		if (transitionType === 'wipeleft') {
			if (!isIncoming) return 'opacity: 1';
			return `clip-path: inset(0 ${(1 - p) * 100}% 0 0)`;
		}
		if (transitionType === 'wiperight') {
			if (!isIncoming) return 'opacity: 1';
			return `clip-path: inset(0 0 0 ${(1 - p) * 100}%)`;
		}
		if (transitionType === 'slideleft') {
			if (isIncoming) return `transform: translateX(${(1 - p) * 100}%)`;
			return `transform: translateX(${-p * 100}%)`;
		}
		return '';
	}

	const incomingTransStyle = $derived(
		outgoingClip && snapshot.video.transitionType !== 'none'
			? transitionLayerStyle(snapshot.video.transitionType, snapshot.video.transitionProgress, true)
			: '',
	);
	const outgoingTransStyle = $derived(
		outgoingClip && snapshot.video.transitionType !== 'none'
			? transitionLayerStyle(snapshot.video.transitionType, snapshot.video.transitionProgress, false)
			: '',
	);

	// ── playback helpers ────────────────────────────────────────────────────

	function playVideoSafely(el: HTMLVideoElement): void {
		const promise = el.play();
		if (promise && typeof promise.catch === 'function') {
			void promise.catch(() => {
				if (!el.muted) {
					autoplayMuted = true;
					el.muted = true;
					void el.play().catch(() => {});
				}
			});
		}
	}

	/** Advance to the next media candidate; all failed → the Retry empty state. */
	function failActiveMedia(): void {
		mediaFailState = {
			key: activeMediaKey,
			count: mediaFailState.key === activeMediaKey ? mediaFailState.count + 1 : 1,
		};
	}

	function handleLoadedMetadata(event: Event): void {
		const el = event.currentTarget as HTMLVideoElement;
		const clip = activeClip;
		if (!clip) return;
		const targetTime = computeClipTargetTime(clip, editor.playhead, el.duration);
		if (Math.abs(el.currentTime - targetTime) > SEEK_EPSILON_SEC) {
			try {
				el.currentTime = targetTime;
			} catch {
				// Ignore seek errors
			}
		} else if (!editor.playing && el.readyState < 2 && targetTime === 0) {
			// Nudge Chromium/Electron to paint frame 0 when paused at start
			try {
				el.currentTime = Math.min(0.001, Number.isFinite(el.duration) ? el.duration : 0.001);
			} catch {
				// Ignore seek errors
			}
		}
		if (Number.isFinite(el.duration) && el.duration > 0) {
			editor.resolveClipSourceDuration(clip.id, el.duration);
		}
		if (editor.playing && el.paused) {
			playVideoSafely(el);
		}
	}

	async function toggleFullscreen(): Promise<void> {
		const target = monitorEl;
		if (!target) return;
		try {
			if (document.fullscreenElement) {
				await document.exitFullscreen();
			} else {
				await target.requestFullscreen();
			}
		} catch {
			// Ignore fullscreen denial
		}
	}

	// ── effects ─────────────────────────────────────────────────────────────

	// Fullscreen listener.
	$effect(() => {
		const onFsChange = () => {
			isFullscreen = Boolean(document.fullscreenElement);
		};
		document.addEventListener('fullscreenchange', onFsChange);
		return () => document.removeEventListener('fullscreenchange', onFsChange);
	});

	// Real-time RAF playback clock: advance `editor.playhead` up to 0.1 s per
	// frame and stop at the end of the cut. Reads/writes happen inside the
	// frame callback, outside effect tracking, so the effect only re-runs on
	// playing/totalDuration changes (source useEffect([playhead, playing, totalDuration])).
	$effect(() => {
		const total = totalDuration;
		if (!editor.playing || total <= 0) return;
		let rafId = 0;
		let lastTs = performance.now();
		const tick = (now: number) => {
			const dt = Math.min(0.1, Math.max(0, (now - lastTs) / 1000));
			lastTs = now;
			const next = editor.playhead + dt;
			if (next >= total) {
				editor.playhead = total;
				editor.playing = false;
				return;
			}
			editor.playhead = next;
			rafId = requestAnimationFrame(tick);
		};
		rafId = requestAnimationFrame(tick);
		return () => cancelAnimationFrame(rafId);
	});

	// Reset the autoplay-mute fallback when the media or the mute choice changes
	// (source useEffect([activeUrl, muted]); declared BEFORE the sync effect so a
	// mute toggle recomputes `el.muted` with the fallback already cleared).
	$effect(() => {
		void activeUrl;
		void editor.previewMuted;
		autoplayMuted = false;
	});

	// Per-frame sync of the active video element (source useEffect on
	// [activeClip, activeUrl, playheadSec, playing, muted, keepClipAudio]).
	$effect(() => {
		const el = activeVideoEl;
		const clip = activeClip;
		const url = activeUrl;
		if (!el || !clip || clip.kind !== 'video' || !url) return;
		const keepAudio = timeline.keepClipAudio;
		const speed = clampNum(clip.speed ?? 1, 0.5, 2.0);
		const targetTime = computeClipTargetTime(clip, editor.playhead, el.duration);
		el.playbackRate = speed;
		el.muted = editor.previewMuted || autoplayMuted || Boolean(clip.muted) || keepAudio === false;
		el.volume = clampNum(clip.volume ?? 1, 0, 1);

		if (editor.playing) {
			if (el.readyState >= 2 && !el.seeking && Math.abs(el.currentTime - targetTime) > 0.35) {
				try {
					el.currentTime = targetTime;
				} catch {
					// Ignore seek errors before metadata loads
				}
			}
			if (el.paused && el.readyState >= 1) {
				playVideoSafely(el);
			}
		} else {
			if (!el.paused) el.pause();
			if (el.readyState < 1) return; // loadedmetadata applies the latest playhead.
			const seek = () => {
				if (Math.abs(el.currentTime - targetTime) <= SEEK_EPSILON_SEC) return;
				try {
					el.currentTime = targetTime;
				} catch {
					// Ignore seek errors if the media was unloaded.
				}
			};
			// Coalesce drags during decoding. Only the newest target should follow an in-flight seek.
			if (el.seeking) {
				el.addEventListener('seeked', seek, { once: true });
				return () => el.removeEventListener('seeked', seek);
			}
			seek();
		}
	});

	// Sync the outgoing transition video: hold the previous clip on its last
	// frame, muted and paused.
	$effect(() => {
		const el = outgoingVideoEl;
		const clip = outgoingClip;
		if (!el || !clip || clip.kind !== 'video') return;
		const speed = clampNum(clip.speed ?? 1, 0.5, 2.0);
		const targetTime = Math.max(
			0,
			(clip.trimStartSec ?? 0) + Math.max(0, clip.durationSec - 0.05) * speed,
		);
		el.muted = true;
		if (!el.paused) el.pause();
		if (Math.abs(el.currentTime - targetTime) > 0.1) {
			try {
				el.currentTime = targetTime;
			} catch {
				// Ignore seek errors
			}
		}
	});

	// Sync all audio tracks (VO, BGM, SFX).
	$effect(() => {
		const ph = editor.playhead;
		const playingNow = editor.playing;
		const mutedNow = editor.previewMuted;
		for (const clip of audioClips) {
			const el = audioEls.get(clip.id);
			if (!el) continue;
			const isActive =
				!clip.muted && !mutedNow && ph >= clip.startSec && ph < clip.startSec + clip.durationSec;
			const speed = clampNum(clip.speed ?? 1, 0.5, 2.0);
			const targetTime = Math.max(0, (clip.trimStartSec ?? 0) + (ph - clip.startSec) * speed);
			el.muted = mutedNow || Boolean(clip.muted);
			el.volume = clampNum(clip.volume ?? 1, 0, 1);
			el.playbackRate = speed;
			if (playingNow && isActive) {
				if (Math.abs(el.currentTime - targetTime) > 0.28) {
					try {
						el.currentTime = targetTime;
					} catch {
						// Ignore seek errors
					}
				}
				if (el.paused) {
					void el.play().catch(() => {});
				}
			} else {
				if (!el.paused) el.pause();
				if (isActive && Math.abs(el.currentTime - targetTime) > 0.08) {
					try {
						el.currentTime = targetTime;
					} catch {
						// Ignore seek errors
					}
				}
			}
		}
	});
</script>

<div class="otv-ve-monitor" bind:this={monitorEl}>
	<div class="otv-ve-stage-viewport">
		<div class="otv-ve-stage-bounds">
			<div
				class="otv-ve-stage-frame"
				style="--ve-aspect: {aspectNumeric}"
				data-aspect={timeline.aspectRatio}
			>
				{#if outgoingClip && outgoingUrl}
					<div class="otv-ve-stage-layer" style={outgoingTransStyle}>
						{#if outgoingClip.kind === 'video'}
							<video
								src={outgoingUrl}
								playsinline
								muted
								preload="auto"
								style:filter={getPreviewCssFilter(outgoingClip)}
								bind:this={outgoingVideoEl}
							></video>
						{:else}
							<img
								src={outgoingUrl}
								alt={outgoingClip.label}
								draggable="false"
								style:filter={getPreviewCssFilter(outgoingClip)}
							/>
						{/if}
					</div>
				{/if}

				{#if activeClip && activeUrl}
					<div
						role="presentation"
						class="otv-ve-stage-layer"
						style={incomingTransStyle}
						onclick={() => (editor.playing = !editor.playing)}
					>
						{#key activeMediaKey}
							{#if activeClip.kind === 'video'}
								<!-- svelte-ignore a11y_media_has_caption -->
								<video
									src={activeUrl}
									playsinline
									preload="auto"
									style:filter={getPreviewCssFilter(activeClip)}
									bind:this={activeVideoEl}
									onloadedmetadata={handleLoadedMetadata}
									onerror={failActiveMedia}
								></video>
							{:else}
								<img
									src={activeUrl}
									alt={activeClip.label}
									draggable="false"
									style:filter={getPreviewCssFilter(activeClip)}
									onerror={failActiveMedia}
								/>
							{/if}
						{/key}
					</div>
				{:else}
					<div class="otv-ve-stage-empty">
						<Icon name="film" size={28} />
						<span>
							{#if activeMediaExhausted}
								{t('editor.cannotPreview', { label: activeClip?.label ?? '' })}
							{:else if timeline.clips.some((c) => c.track === 'video')}
								{t('editor.emptyNoClip')}
							{:else}
								{t('editor.emptyNoMedia')}
							{/if}
						</span>
						{#if activeMediaExhausted}
							<Button
								variant="secondary"
								size="sm"
								onclick={() => (mediaFailState = { key: activeMediaKey, count: 0 })}
							>
								<span>{t('editor.retryPreview')}</span>
							</Button>
						{/if}
					</div>
				{/if}

				{#if snapshot.subtitles.length > 0}
					<div
						class="otv-ve-subtitle-overlay"
						aria-live="polite"
						style="--caption-white: {subtitleInk.white}; --caption-black: {subtitleInk.black}; --caption-yellow: {subtitleInk.yellow}; --caption-classic-bar: {subtitleInk.classicBar}; --caption-vivid-bar: {subtitleInk.vividBar}"
					>
						{#each snapshot.subtitles as sub (sub.id)}
							{@const styleKind = sub.style ?? timeline.defaultSubtitleStyle ?? 'classic'}
							<div class="otv-ve-subtitle-cue style-{styleKind}">{sub.text}</div>
						{/each}
					</div>
				{/if}

				<div class="otv-ve-stage-badge">
					<span>{timeline.aspectRatio}</span>
					<span>·</span>
					<span>{timeline.resolution}</span>
					<span>·</span>
					<span>{timeline.fps}fps</span>
				</div>
			</div>
		</div>
	</div>

	<!-- Hidden synced audio track elements -->
	<div class="otv-ve-hidden-audio" aria-hidden="true">
		{#each audioClips as clip (clip.id)}
			{@const src = assetUrl(clip.assetPath)}
			{#if src}
				<!-- svelte-ignore a11y_media_has_caption -->
				<audio {src} preload="auto" use:attachAudio={clip.id}></audio>
			{/if}
		{/each}
	</div>

	<div class="otv-ve-transport">
		<div class="otv-ve-transport-group">
			<button
				type="button"
				class="otv-ve-tb-btn"
				aria-label={t('editor.jumpStart')}
				title={t('editor.jumpStart')}
				onclick={() => {
					editor.playing = false;
					editor.playhead = 0;
				}}
			>
				<Icon name="skip-back" size={14} />
			</button>
			<button
				type="button"
				class="otv-ve-tb-btn"
				aria-label={t('editor.stepBack')}
				title={t('editor.stepBack')}
				onclick={() => editor.nudge(-0.1)}
			>
				<Icon name="chevron-left" size={14} />
			</button>
			<Button
				variant="primary"
				size="sm"
				disabled={totalDuration <= 0}
				title={editor.playing ? t('editor.pause') : t('editor.play')}
				onclick={() => editor.togglePlay()}
			>
				<Icon name={editor.playing ? 'pause' : 'play'} size={13} />
				<span>{editor.playing ? t('editor.pause') : t('editor.play')}</span>
			</Button>
			<button
				type="button"
				class="otv-ve-tb-btn"
				aria-label={t('editor.stepForward')}
				title={t('editor.stepForward')}
				onclick={() => editor.nudge(0.1)}
			>
				<Icon name="chevron-right" size={14} />
			</button>
			<button
				type="button"
				class="otv-ve-tb-btn"
				aria-label={t('editor.jumpEnd')}
				title={t('editor.jumpEnd')}
				onclick={() => {
					editor.playing = false;
					editor.playhead = totalDuration;
				}}
			>
				<Icon name="skip-forward" size={14} />
			</button>
		</div>

		<div class="otv-ve-timecode">
			<span class="otv-ve-timecode-now">{formatTimecode(editor.playhead, timeline.fps)}</span>
			<span class="otv-ve-timecode-sep">/</span>
			<span class="otv-ve-timecode-total">{formatTimecode(totalDuration, timeline.fps)}</span>
		</div>

		<div class="otv-ve-transport-group">
			<button
				type="button"
				class="otv-ve-tb-btn otv-editor-toggle"
				aria-pressed={editor.previewMuted}
				aria-label={editor.previewMuted ? t('editor.unmutePreview') : t('editor.mutePreview')}
				title={editor.previewMuted ? t('editor.unmutePreview') : t('editor.mutePreview')}
				onclick={() => (editor.previewMuted = !editor.previewMuted)}
			>
				<Icon name={editor.previewMuted ? 'volume-mute' : 'volume'} size={14} />
			</button>
			<button
				type="button"
				class="otv-ve-tb-btn"
				aria-label={isFullscreen ? t('editor.exitFullscreen') : t('editor.fullscreen')}
				title={isFullscreen ? t('editor.exitFullscreen') : t('editor.fullscreen')}
				onclick={() => void toggleFullscreen()}
			>
				<Icon name={isFullscreen ? 'minimize' : 'maximize'} size={14} />
			</button>
		</div>
	</div>
</div>

<style>
	/* open-design-ui IconButton replacement (the ported stylesheet ships no
	   icon-button rule): ghost pill sized to sit next to the transport buttons,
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
</style>

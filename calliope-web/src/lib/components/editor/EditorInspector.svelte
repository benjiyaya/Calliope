<!--
	Ported from nexu-io/opentv web/src/components/workbenches/videoeditor/EditorInspector.tsx (Apache-2.0).
-->
<script lang="ts">
	/**
	 * The right-hand inspector: four mutually exclusive panes chosen by
	 * `editor.selection` — subtitle cue, audio clip, video/image clip, or (when
	 * nothing is selected) project settings.
	 *
	 * History discipline (the store API's whole point): sliders and text fields
	 * patch with `record = false` while the gesture runs, then commit exactly
	 * one undo entry on release/blur via `editor.commitSnapshot(before, after)`
	 * where `before` is the timeline captured when the gesture started; number
	 * inputs and pill buttons commit once per change. opentv's SelectDropdown
	 * became a native `<select class="otv-ve-input">` and its IconButton a
	 * scoped `otv-ve-tb-btn` (the ported stylesheet has no icon-button rule).
	 * Calliope deviation: the burn on/off toggle became an Off / Soft / Burned
	 * `Segmented` row bound to `editor.subtitleMode`.
	 */
	import { assetUrl } from '$lib/api';
	import Button from '$lib/components/ui/Button.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Segmented from '$lib/components/ui/Segmented.svelte';
	import Slider from '$lib/components/ui/Slider.svelte';
	import { FPS_CHOICES, type EditorStore } from '$lib/editor/editorStore.svelte';
	import { subtitleInk } from '$lib/editor/subtitleInk';
	import {
		MIN_CLIP_DURATION_SEC,
		clampNum,
		getPreviewCssFilter,
		roundSec,
	} from '$lib/editor/timelineUtils';
	import type {
		EditorFilterPreset,
		EditorSubtitleItem,
		EditorTimelineClip,
		EditorTimelineState,
		EditorTrackKind,
		EditorTransitionType,
		SubtitleMode,
		SubtitleStyleKind,
	} from '$lib/editor/types';
	import { t } from '$lib/i18n.svelte';

	interface Props {
		editor: EditorStore;
	}

	let { editor }: Props = $props();

	// ── source constants ────────────────────────────────────────────────

	const PRIMARY_SPEED_PRESETS = [0.5, 1, 1.5, 2] as const;

	const TRANSITION_TYPES: readonly EditorTransitionType[] = [
		'none',
		'fade',
		'dissolve',
		'wipeleft',
		'wiperight',
		'slideleft',
	];

	const FILTER_PRESETS: readonly EditorFilterPreset[] = [
		'none',
		'cinema',
		'noir',
		'warm',
		'cool',
		'vivid',
	];

	const SUBTITLE_STYLES: readonly SubtitleStyleKind[] = ['classic', 'cinema', 'vivid'];

	/** Calliope: opentv's hardcoded zh/en label pairs became i18n lookups. */
	const FILTER_LABEL_KEYS: Record<string, string> = {
		none: 'editor.filter.none',
		cinema: 'editor.filter.cinema',
		noir: 'editor.filter.noir',
		warm: 'editor.filter.warm',
		cool: 'editor.filter.cool',
		vivid: 'editor.filter.vivid',
	};
	const TRANSITION_LABEL_KEYS: Record<string, string> = {
		none: 'editor.transition.none',
		fade: 'editor.transition.fade',
		dissolve: 'editor.transition.dissolve',
		wipeleft: 'editor.transition.wipeleft',
		wiperight: 'editor.transition.wiperight',
		slideleft: 'editor.transition.slideleft',
	};

	// ── derived document views ──────────────────────────────────────────

	const timeline = $derived(editor.timeline);
	const selectedClip = $derived(editor.selectedClip);
	const selectedSubtitle = $derived(editor.selectedSubtitle);
	/** The playhead sits strictly inside the SELECTED clip (source `canSplitHere`). */
	const canSplitHere = $derived.by(() => {
		const clip = selectedClip;
		if (!clip) return false;
		return (
			editor.playhead > clip.startSec + 0.1 &&
			editor.playhead < clip.startSec + clip.durationSec - 0.1
		);
	});

	const audioTrackOptions: ReadonlyArray<{ id: Exclude<EditorTrackKind, 'video'>; label: string }> =
		$derived([
			{ id: 'audio-vo', label: t('editor.role.voice') },
			{ id: 'audio-bgm', label: t('editor.role.bgm') },
			{ id: 'audio-sfx', label: t('editor.role.sfx') },
		]);

	const subtitleModeOptions: ReadonlyArray<{ value: SubtitleMode; label: string }> = $derived([
		{ value: 'off', label: t('editor.subtitle.off') },
		{ value: 'soft', label: t('editor.subtitle.soft') },
		{ value: 'burn', label: t('editor.subtitle.burn') },
	]);

	// ── history-safe gesture bookkeeping ────────────────────────────────

	/** Timeline captured on the first input tick of a slider gesture. */
	let gestureBefore: EditorTimelineState | null = null;
	/** Timeline captured when a text field gains focus. */
	let textBefore: EditorTimelineState | null = null;

	function beginGesture(): void {
		if (!gestureBefore) gestureBefore = editor.timeline;
	}

	function endGesture(): void {
		const before = gestureBefore;
		gestureBefore = null;
		if (before) editor.commitSnapshot(before, editor.timeline);
	}

	function beginText(): void {
		if (!textBefore) textBefore = editor.timeline;
	}

	function endText(): void {
		const before = textBefore;
		textBefore = null;
		if (before) editor.commitSnapshot(before, editor.timeline);
	}

	// ── helpers ─────────────────────────────────────────────────────────

	let subTextEl: HTMLTextAreaElement | null = $state(null);

	// A freshly added empty cue starts focused (source `autoFocus={!…text}`).
	$effect(() => {
		const sub = selectedSubtitle;
		if (sub && !sub.text) subTextEl?.focus();
	});

	/** Audio trim-start slider body (source `onPreview`/`onCommit`). */
	function applyAudioTrimIn(clipId: string, val: number, trimEndSec: number, speed: number): void {
		const clampedIn = Math.min(val, Math.max(0, trimEndSec - MIN_CLIP_DURATION_SEC));
		const nextDur = Math.max(MIN_CLIP_DURATION_SEC, (trimEndSec - clampedIn) / speed);
		editor.patchClip(clipId, { trimStartSec: roundSec(clampedIn), durationSec: roundSec(nextDur) }, false);
	}

	/** Video trim-start slider body — bounds mirror the trim-in number input. */
	function applyVideoTrimIn(clipId: string, val: number, trimEndSec: number, speed: number): void {
		const nextIn = clampNum(val, 0, Math.max(0, trimEndSec - MIN_CLIP_DURATION_SEC));
		const nextDur = Math.max(MIN_CLIP_DURATION_SEC, (trimEndSec - nextIn) / speed);
		editor.patchClip(clipId, { trimStartSec: roundSec(nextIn), durationSec: roundSec(nextDur) }, false);
	}

	function clipHeaderText(clip: EditorTimelineClip): string {
		if (clip.track !== 'video') return clip.label || t('editor.kind.audio');
		return clip.label || (clip.kind === 'video' ? t('editor.kind.video') : t('editor.kind.image'));
	}
</script>

{#if selectedSubtitle}
	<!-- 1. Subtitle Inspector -->
	{@const sub = selectedSubtitle as EditorSubtitleItem}
	{@const activeStyle = sub.style ?? timeline.defaultSubtitleStyle ?? 'classic'}
	{@const dur = Math.max(0.3, roundSec(sub.endSec - sub.startSec))}
	<div class="otv-ve-inspector">
		<div class="otv-ve-inspector-head">
			<div class="otv-ve-inspector-title">
				<Icon name="subtitles" size={15} />
				<span class="otv-ve-inspector-title-text">{t('editor.bin.subtitles')}</span>
			</div>
			<div class="otv-ve-inspector-head-right">
				<span class="otv-ve-pill-badge is-info">{dur.toFixed(1)}s</span>
				<button
					type="button"
					class="otv-ve-tb-btn"
					aria-label={t('editor.inspector.project')}
					title={t('editor.inspector.project')}
					onclick={() => editor.selectClip(null)}
				>
					<Icon name="settings" size={13} />
				</button>
			</div>
		</div>

		<div class="otv-ve-inspector-body">
			<div class="otv-ve-field">
				<label class="otv-ve-label" for="ve-sub-text">{t('editor.inspector.subtitleText')}</label>
				<textarea
					id="ve-sub-text"
					class="otv-ve-textarea"
					rows="3"
					placeholder={t('editor.inspector.subtitlePlaceholder')}
					bind:this={subTextEl}
					value={sub.text}
					onfocus={beginText}
					oninput={(e) => {
						beginText();
						editor.patchSubtitle(sub.id, { text: e.currentTarget.value }, false);
					}}
					onblur={endText}
				></textarea>
			</div>

			<div class="otv-ve-field">
				<span class="otv-ve-label">{t('editor.inspector.subtitleStyle')}</span>
				<div class="otv-ve-filter-grid">
					{#each SUBTITLE_STYLES as st (st)}
						<button
							type="button"
							class="otv-ve-filter-tile"
							class:is-active={activeStyle === st}
							onclick={() => {
								if (activeStyle !== st) editor.patchSubtitle(sub.id, { style: st });
							}}
						>
							<span
								class="ve-sub-preview"
								style:--ink-white={subtitleInk.white}
								style:--ink-black={subtitleInk.black}
								style:--ink-yellow={subtitleInk.yellow}
								style:--ink-classic-bar={subtitleInk.classicBar}
								style:--ink-vivid-bar={subtitleInk.vividBar}
							>
								<span
									class="ve-sub-cue"
									class:style-classic={st === 'classic'}
									class:style-cinema={st === 'cinema'}
									class:style-vivid={st === 'vivid'}>Aa</span
								>
							</span>
							<span class="otv-ve-filter-name">{t(`editor.subtitleStyle.${st}`)}</span>
						</button>
					{/each}
				</div>
				<Button variant="secondary" size="sm" onclick={() => editor.applyStyleToAll(activeStyle)}>
					{t('editor.inspector.applyAll')}
				</Button>
			</div>

			<details class="otv-ve-disclosure">
				<summary class="otv-ve-disclosure-summary">
					<span class="otv-ve-disclosure-title">{t('editor.inspector.trimTiming')}</span>
					<span class="otv-ve-disclosure-meta">
						<span class="otv-ve-disclosure-value">
							{sub.startSec.toFixed(1)}s – {sub.endSec.toFixed(1)}s
						</span>
						<span class="otv-ve-disclosure-chevron"><Icon name="chevron-right" size={13} /></span>
					</span>
				</summary>
				<div class="otv-ve-disclosure-body">
					<div class="otv-ve-field-grid">
						<div class="otv-ve-field">
							<label class="otv-ve-label" for="ve-sub-start"
								>{t('editor.inspector.startTime')} (s)</label
							>
							<input
								id="ve-sub-start"
								type="number"
								step="0.1"
								min="0"
								class="otv-ve-input"
								value={sub.startSec}
								onchange={(e) => {
									const val = Math.max(0, Number(e.currentTarget.value) || 0);
									editor.patchSubtitle(sub.id, {
										startSec: roundSec(val),
										endSec: Math.max(roundSec(val + 0.3), sub.endSec),
									});
								}}
							/>
						</div>

						<div class="otv-ve-field">
							<label class="otv-ve-label" for="ve-sub-end"
								>{t('editor.inspector.endTime')} (s)</label
							>
							<input
								id="ve-sub-end"
								type="number"
								step="0.1"
								min="0.3"
								class="otv-ve-input"
								value={sub.endSec}
								onchange={(e) => {
									const val = Math.max(
										sub.startSec + 0.3,
										Number(e.currentTarget.value) || sub.startSec + 0.5,
									);
									editor.patchSubtitle(sub.id, { endSec: roundSec(val) });
								}}
							/>
						</div>
					</div>
				</div>
			</details>
		</div>

		<div class="otv-ve-inspector-footer">
			<Button variant="danger" size="sm" onclick={() => editor.deleteSelection()}>
				<Icon name="trash" size={13} />
				{t('editor.inspector.deleteSubtitle')}
			</Button>
		</div>
	</div>
{:else if selectedClip && selectedClip.track !== 'video'}
	<!-- 2. Audio Clip Inspector -->
	{@const clip = selectedClip as EditorTimelineClip}
	{@const trimStart = clip.trimStartSec ?? 0}
	{@const speed = clampNum(clip.speed ?? 1, 0.5, 2.0)}
	{@const maxSource = Math.max(
		trimStart + clip.durationSec * speed,
		clip.sourceDurationSec ?? trimStart + clip.durationSec * speed,
	)}
	{@const trimEnd = clip.trimEndSec ?? roundSec(trimStart + clip.durationSec * speed)}
	{@const maxAudioTrimStart = Math.max(MIN_CLIP_DURATION_SEC, roundSec(trimEnd - MIN_CLIP_DURATION_SEC))}
	{@const maxAudioDur = Math.max(MIN_CLIP_DURATION_SEC, roundSec((maxSource - trimStart) / speed))}
	{@const volPercent = Math.round((clip.volume ?? 1) * 100)}
	<div class="otv-ve-inspector">
		<div class="otv-ve-inspector-head">
			<div class="otv-ve-inspector-title">
				<Icon name="music" size={15} />
				<span class="otv-ve-inspector-title-text" title={clip.label}>{clipHeaderText(clip)}</span>
			</div>
			<div class="otv-ve-inspector-head-right">
				<span class="otv-ve-pill-badge is-neutral">{clip.durationSec.toFixed(1)}s</span>
				<button
					type="button"
					class="otv-ve-tb-btn"
					aria-label={t('editor.inspector.project')}
					title={t('editor.inspector.project')}
					onclick={() => editor.selectClip(null)}
				>
					<Icon name="settings" size={13} />
				</button>
			</div>
		</div>

		<div class="otv-ve-inspector-body">
			<div class="otv-ve-field">
				<span class="otv-ve-label">{t('editor.inspector.audioTrack')}</span>
				<div class="otv-ve-pill-grid is-cols-3">
					{#each audioTrackOptions as opt (opt.id)}
						<button
							type="button"
							class="otv-editor-toggle"
							aria-pressed={clip.track === opt.id}
							onclick={() => editor.patchClip(clip.id, { track: opt.id })}
						>
							{opt.label}
						</button>
					{/each}
				</div>
			</div>

			<div class="otv-ve-field">
				<div class="otv-ve-label-row">
					<span class="otv-ve-label">{t('editor.inspector.volume')}</span>
					<span class="otv-ve-value">{clip.muted ? t('editor.muted') : `${volPercent}%`}</span>
				</div>
				<div class="otv-ve-slider-with-btn">
					<div class="otv-ve-slider-grow">
						<Slider
							label={t('editor.inspector.volume')}
							value={volPercent}
							min={0}
							max={200}
							step={5}
							disabled={clip.muted === true}
							oninput={(v) => {
								beginGesture();
								editor.patchClip(clip.id, { volume: roundSec(v / 100) }, false);
							}}
							onchange={(v) => {
								beginGesture();
								editor.patchClip(clip.id, { volume: roundSec(v / 100) }, false);
								endGesture();
							}}
						/>
					</div>
					<button
						type="button"
						class="otv-ve-tb-btn"
						aria-pressed={clip.muted === true}
						aria-label={clip.muted ? t('editor.unmuteTrack') : t('editor.muteTrack')}
						title={clip.muted ? t('editor.unmuteTrack') : t('editor.muteTrack')}
						onclick={() => editor.patchClip(clip.id, { muted: !clip.muted })}
					>
						<Icon name={clip.muted ? 'volume-mute' : 'volume'} size={13} />
					</button>
				</div>
			</div>

			<details class="otv-ve-disclosure">
				<summary class="otv-ve-disclosure-summary">
					<span class="otv-ve-disclosure-title">{t('editor.inspector.trimTiming')}</span>
					<span class="otv-ve-disclosure-meta">
						<span class="otv-ve-disclosure-value">{trimStart.toFixed(1)}s – {trimEnd.toFixed(1)}s</span>
						<span class="otv-ve-disclosure-chevron"><Icon name="chevron-right" size={13} /></span>
					</span>
				</summary>
				<div class="otv-ve-disclosure-body">
					<div class="otv-ve-field">
						<label class="otv-ve-label" for="ve-audio-name">{t('editor.inspector.clipName')}</label>
						<input
							id="ve-audio-name"
							type="text"
							class="otv-ve-input"
							value={clip.label}
							onfocus={beginText}
							oninput={(e) => {
								beginText();
								editor.patchClip(clip.id, { label: e.currentTarget.value }, false);
							}}
							onblur={endText}
						/>
					</div>

					<div class="otv-ve-field-grid">
						<div class="otv-ve-field">
							<label class="otv-ve-label" for="ve-audio-start"
								>{t('editor.inspector.startTime')} (s)</label
							>
							<input
								id="ve-audio-start"
								type="number"
								step="0.1"
								min="0"
								class="otv-ve-input"
								value={clip.startSec}
								onchange={(e) =>
									editor.patchClip(clip.id, {
										startSec: roundSec(Math.max(0, Number(e.currentTarget.value) || 0)),
									})}
							/>
						</div>

						<div class="otv-ve-field">
							<label class="otv-ve-label" for="ve-audio-dur"
								>{t('editor.inspector.duration')} (s)</label
							>
							<input
								id="ve-audio-dur"
								type="number"
								step="0.1"
								min={MIN_CLIP_DURATION_SEC}
								max={maxAudioDur}
								class="otv-ve-input"
								value={clip.durationSec}
								onchange={(e) => {
									const parsed = Number(e.currentTarget.value);
									const nextDur = clampNum(
										Number.isFinite(parsed) ? parsed : MIN_CLIP_DURATION_SEC,
										MIN_CLIP_DURATION_SEC,
										maxAudioDur,
									);
									editor.patchClip(clip.id, {
										durationSec: roundSec(nextDur),
										trimEndSec: roundSec(trimStart + nextDur * speed),
									});
								}}
							/>
						</div>
					</div>

					<div class="otv-ve-field-grid">
						<div class="otv-ve-field">
							<label class="otv-ve-label" for="ve-audio-trim-in"
								>{t('editor.inspector.trimIn')} (s)</label
							>
							<input
								id="ve-audio-trim-in"
								type="number"
								step="0.1"
								min="0"
								max={Math.max(0, roundSec(trimEnd - MIN_CLIP_DURATION_SEC))}
								class="otv-ve-input"
								value={trimStart}
								onchange={(e) => {
									const nextIn = clampNum(
										Number(e.currentTarget.value) || 0,
										0,
										Math.max(0, trimEnd - MIN_CLIP_DURATION_SEC),
									);
									const nextDur = Math.max(MIN_CLIP_DURATION_SEC, (trimEnd - nextIn) / speed);
									editor.patchClip(clip.id, {
										trimStartSec: roundSec(nextIn),
										durationSec: roundSec(nextDur),
									});
								}}
							/>
						</div>
						<div class="otv-ve-field">
							<label class="otv-ve-label" for="ve-audio-trim-out"
								>{t('editor.inspector.trimOut')} (s)</label
							>
							<input
								id="ve-audio-trim-out"
								type="number"
								step="0.1"
								min={roundSec(trimStart + MIN_CLIP_DURATION_SEC)}
								max={Math.max(roundSec(trimStart + MIN_CLIP_DURATION_SEC), roundSec(maxSource))}
								class="otv-ve-input"
								value={trimEnd}
								onchange={(e) => {
									const parsed = Number(e.currentTarget.value);
									const nextOut = clampNum(
										Number.isFinite(parsed) ? parsed : trimStart + MIN_CLIP_DURATION_SEC,
										trimStart + MIN_CLIP_DURATION_SEC,
										Math.max(trimStart + MIN_CLIP_DURATION_SEC, maxSource),
									);
									const nextDur = Math.max(MIN_CLIP_DURATION_SEC, (nextOut - trimStart) / speed);
									editor.patchClip(clip.id, {
										trimEndSec: roundSec(nextOut),
										durationSec: roundSec(nextDur),
									});
								}}
							/>
						</div>
					</div>

					<Slider
						label={t('editor.inspector.trimIn')}
						value={Math.min(trimStart, maxAudioTrimStart)}
						min={0}
						max={maxAudioTrimStart}
						step={0.1}
						disabled={trimEnd <= MIN_CLIP_DURATION_SEC * 2 + 0.01}
						oninput={(v) => {
							beginGesture();
							applyAudioTrimIn(clip.id, v, trimEnd, speed);
						}}
						onchange={(v) => {
							beginGesture();
							applyAudioTrimIn(clip.id, v, trimEnd, speed);
							endGesture();
						}}
					/>
				</div>
			</details>
		</div>

		<div class="otv-ve-inspector-footer">
			<Button variant="secondary" size="sm" disabled={!canSplitHere} onclick={() => editor.splitAtPlayhead()}>
				<Icon name="scissors" size={13} />
				{t('editor.split')}
			</Button>
			<Button variant="danger" size="sm" onclick={() => editor.deleteSelection()}>
				<Icon name="trash" size={13} />
				{t('editor.delete')}
			</Button>
		</div>
	</div>
{:else if selectedClip && selectedClip.track === 'video'}
	<!-- 3. Video / Image Clip Inspector -->
	{@const clip = selectedClip as EditorTimelineClip}
	{@const isVideo = clip.kind === 'video'}
	{@const speed = clampNum(clip.speed ?? 1, 0.5, 2.0)}
	{@const trimStart = clip.trimStartSec ?? 0}
	{@const maxSource = isVideo
		? Math.max(
				trimStart + clip.durationSec * speed,
				clip.sourceDurationSec ?? trimStart + clip.durationSec * speed,
			)
		: 60}
	{@const trimEnd = clip.trimEndSec ?? roundSec(trimStart + clip.durationSec * speed)}
	{@const maxClipDur = Math.max(MIN_CLIP_DURATION_SEC, roundSec((maxSource - trimStart) / speed))}
	{@const isAtMinDur = maxClipDur <= MIN_CLIP_DURATION_SEC + 0.01}
	{@const volPercent = Math.round((clip.volume ?? 1) * 100)}
	{@const brightness = clip.brightness ?? 0}
	{@const contrast = clip.contrast ?? 1}
	{@const saturation = clip.saturation ?? 1}
	{@const activeFilter = clip.filterPreset ?? 'none'}
	{@const isColorCustomized =
		activeFilter !== 'none' ||
		Math.abs(brightness) > 0.001 ||
		Math.abs(contrast - 1) > 0.001 ||
		Math.abs(saturation - 1) > 0.001}
	{@const colorSummary =
		activeFilter !== 'none'
			? t(FILTER_LABEL_KEYS[activeFilter] ?? activeFilter)
			: isColorCustomized
				? t('editor.inspector.adjusted')
				: t('editor.inspector.original')}
	{@const activeTransition = clip.transitionIn ?? 'none'}
	{@const transitionSummary =
		activeTransition !== 'none'
			? `${t(TRANSITION_LABEL_KEYS[activeTransition] ?? activeTransition)} · ${(clip.transitionDurationSec ?? 0.5).toFixed(1)}s`
			: t('editor.transition.none')}
	{@const thumbSrc = clip.thumbnailUrl ?? assetUrl(clip.assetPath)}
	<div class="otv-ve-inspector">
		<div class="otv-ve-inspector-head">
			<div class="otv-ve-inspector-title">
				<Icon name={isVideo ? 'film' : 'image'} size={15} />
				<span class="otv-ve-inspector-title-text" title={clip.label}>{clipHeaderText(clip)}</span>
			</div>
			<div class="otv-ve-inspector-head-right">
				<span class="otv-ve-pill-badge is-neutral">{clip.durationSec.toFixed(1)}s</span>
				<button
					type="button"
					class="otv-ve-tb-btn"
					aria-label={t('editor.inspector.project')}
					title={t('editor.inspector.project')}
					onclick={() => editor.selectClip(null)}
				>
					<Icon name="settings" size={13} />
				</button>
			</div>
		</div>

		<div class="otv-ve-inspector-body">
			<!-- Primary: Clip Duration Slider -->
			<div class="otv-ve-field">
				<div class="otv-ve-label-row">
					<span class="otv-ve-label">{t('editor.inspector.clipDuration')}</span>
					<span class="otv-ve-value">{trimStart.toFixed(1)}s – {trimEnd.toFixed(1)}s</span>
				</div>
				<Slider
					label={t('editor.inspector.clipDuration')}
					value={clampNum(clip.durationSec, MIN_CLIP_DURATION_SEC, maxClipDur)}
					min={MIN_CLIP_DURATION_SEC}
					max={maxClipDur}
					step={0.1}
					disabled={isAtMinDur}
					oninput={(nextDur) => {
						beginGesture();
						editor.patchClip(
							clip.id,
							{
								durationSec: roundSec(nextDur),
								trimEndSec: roundSec(trimStart + nextDur * speed),
							},
							false,
						);
					}}
					onchange={(nextDur) => {
						beginGesture();
						editor.patchClip(
							clip.id,
							{
								durationSec: roundSec(nextDur),
								trimEndSec: roundSec(trimStart + nextDur * speed),
							},
							false,
						);
						endGesture();
					}}
				/>
				{#if isAtMinDur}
					<span class="otv-ve-field-note">{t('editor.inspector.atMinDuration')}</span>
				{/if}
			</div>

			<!-- Primary: Speed (Video only) -->
			{#if isVideo}
				<div class="otv-ve-field">
					<div class="otv-ve-label-row">
						<span class="otv-ve-label">{t('editor.inspector.speed')}</span>
						<span class="otv-ve-value">{speed}x</span>
					</div>
					<div class="otv-ve-pill-grid is-cols-4">
						{#each PRIMARY_SPEED_PRESETS as sp (sp)}
							<button
								type="button"
								class="otv-editor-toggle"
								aria-pressed={Math.abs(speed - sp) < 0.01}
								onclick={() => {
									const sourceSpan = Math.max(0.2, trimEnd - trimStart);
									const nextDur = Math.max(MIN_CLIP_DURATION_SEC, roundSec(sourceSpan / sp));
									editor.patchClip(clip.id, { speed: sp, durationSec: nextDur });
								}}
							>
								{sp}x
							</button>
						{/each}
					</div>
				</div>
			{/if}

			<!-- Primary: Volume + Mute (Video only) -->
			{#if isVideo}
				<div class="otv-ve-field">
					<div class="otv-ve-label-row">
						<span class="otv-ve-label">{t('editor.inspector.clipAudio')}</span>
						<span class="otv-ve-value">{clip.muted ? t('editor.muted') : `${volPercent}%`}</span>
					</div>
					<div class="otv-ve-slider-with-btn">
						<div class="otv-ve-slider-grow">
							<Slider
								label={t('editor.inspector.volume')}
								value={volPercent}
								min={0}
								max={200}
								step={5}
								disabled={clip.muted === true}
								oninput={(v) => {
									beginGesture();
									editor.patchClip(clip.id, { volume: roundSec(v / 100) }, false);
								}}
								onchange={(v) => {
									beginGesture();
									editor.patchClip(clip.id, { volume: roundSec(v / 100) }, false);
									endGesture();
								}}
							/>
						</div>
						<button
							type="button"
							class="otv-ve-tb-btn"
							aria-pressed={clip.muted === true}
							aria-label={clip.muted ? t('editor.unmuteTrack') : t('editor.muteTrack')}
							title={clip.muted ? t('editor.unmuteTrack') : t('editor.muteTrack')}
							onclick={() => editor.patchClip(clip.id, { muted: !clip.muted })}
						>
							<Icon name={clip.muted ? 'volume-mute' : 'volume'} size={13} />
						</button>
					</div>
				</div>
			{/if}

			<!-- Progressive Disclosure 1: Color Grade -->
			<details class="otv-ve-disclosure">
				<summary class="otv-ve-disclosure-summary">
					<span class="otv-ve-disclosure-title">{t('editor.inspector.colorGrade')}</span>
					<span class="otv-ve-disclosure-meta">
						<span class="otv-ve-disclosure-value">{colorSummary}</span>
						<span class="otv-ve-disclosure-chevron"><Icon name="chevron-right" size={13} /></span>
					</span>
				</summary>
				<div class="otv-ve-disclosure-body">
					<div class="otv-ve-filter-grid">
						{#each FILTER_PRESETS as f (f)}
							<button
								type="button"
								class="otv-ve-filter-tile"
								class:is-active={activeFilter === f}
								onclick={() => editor.patchClip(clip.id, { filterPreset: f })}
							>
								<span class="otv-ve-filter-swatch" style:filter={getPreviewCssFilter({ filterPreset: f })}>
									{#if thumbSrc && clip.kind === 'image'}
										<img src={thumbSrc} alt="" />
									{:else}
										<span class="otv-ve-filter-grad"></span>
									{/if}
								</span>
								<span class="otv-ve-filter-name">{t(FILTER_LABEL_KEYS[f] ?? f)}</span>
							</button>
						{/each}
					</div>

					<div class="otv-ve-color-sliders">
						<div class="otv-ve-slider-row">
							<div class="otv-ve-label-row">
								<span>{t('editor.inspector.brightness')}</span>
								<span>{brightness > 0 ? `+${brightness.toFixed(2)}` : brightness.toFixed(2)}</span>
							</div>
							<Slider
								label={t('editor.inspector.brightness')}
								value={brightness}
								min={-0.5}
								max={0.5}
								step={0.05}
								oninput={(v) => {
									beginGesture();
									editor.patchClip(clip.id, { brightness: roundSec(v) }, false);
								}}
								onchange={(v) => {
									beginGesture();
									editor.patchClip(clip.id, { brightness: roundSec(v) }, false);
									endGesture();
								}}
							/>
						</div>

						<div class="otv-ve-slider-row">
							<div class="otv-ve-label-row">
								<span>{t('editor.inspector.contrast')}</span>
								<span>{contrast.toFixed(2)}</span>
							</div>
							<Slider
								label={t('editor.inspector.contrast')}
								value={contrast}
								min={0.5}
								max={1.8}
								step={0.05}
								oninput={(v) => {
									beginGesture();
									editor.patchClip(clip.id, { contrast: roundSec(v) }, false);
								}}
								onchange={(v) => {
									beginGesture();
									editor.patchClip(clip.id, { contrast: roundSec(v) }, false);
									endGesture();
								}}
							/>
						</div>

						<div class="otv-ve-slider-row">
							<div class="otv-ve-label-row">
								<span>{t('editor.inspector.saturation')}</span>
								<span>{saturation.toFixed(2)}</span>
							</div>
							<Slider
								label={t('editor.inspector.saturation')}
								value={saturation}
								min={0}
								max={2}
								step={0.05}
								oninput={(v) => {
									beginGesture();
									editor.patchClip(clip.id, { saturation: roundSec(v) }, false);
								}}
								onchange={(v) => {
									beginGesture();
									editor.patchClip(clip.id, { saturation: roundSec(v) }, false);
									endGesture();
								}}
							/>
						</div>
					</div>

					{#if isColorCustomized}
						<Button
							variant="ghost"
							size="sm"
							onclick={() =>
								editor.patchClip(clip.id, {
									filterPreset: 'none',
									brightness: 0,
									contrast: 1,
									saturation: 1,
								})}
						>
							<Icon name="refresh" size={12} />
							{t('editor.inspector.resetColor')}
						</Button>
					{/if}
				</div>
			</details>

			<!-- Progressive Disclosure 2: Transition In -->
			<details class="otv-ve-disclosure">
				<summary class="otv-ve-disclosure-summary">
					<span class="otv-ve-disclosure-title">{t('editor.inspector.transition')}</span>
					<span class="otv-ve-disclosure-meta">
						<span class="otv-ve-disclosure-value">{transitionSummary}</span>
						<span class="otv-ve-disclosure-chevron"><Icon name="chevron-right" size={13} /></span>
					</span>
				</summary>
				<div class="otv-ve-disclosure-body">
					<!-- Calliope: opentv's SelectDropdown became a native select. -->
					<select
						class="otv-ve-input"
						aria-label={t('editor.inspector.transition')}
						value={activeTransition}
						onchange={(e) =>
							editor.patchClip(clip.id, {
								transitionIn: e.currentTarget.value as EditorTransitionType,
								transitionDurationSec: clip.transitionDurationSec ?? 0.5,
							})}
					>
						{#each TRANSITION_TYPES as tr (tr)}
							<option value={tr}>{t(TRANSITION_LABEL_KEYS[tr])}</option>
						{/each}
					</select>
					{#if activeTransition !== 'none'}
						<div class="otv-ve-slider-row">
							<div class="otv-ve-label-row">
								<span>{t('editor.inspector.transitionDuration')}</span>
								<span>{(clip.transitionDurationSec ?? 0.5).toFixed(1)}s</span>
							</div>
							<Slider
								label={t('editor.inspector.transitionDuration')}
								value={clip.transitionDurationSec ?? 0.5}
								min={0.2}
								max={2.0}
								step={0.1}
								oninput={(v) => {
									beginGesture();
									editor.patchClip(clip.id, { transitionDurationSec: roundSec(v) }, false);
								}}
								onchange={(v) => {
									beginGesture();
									editor.patchClip(clip.id, { transitionDurationSec: roundSec(v) }, false);
									endGesture();
								}}
							/>
						</div>
					{/if}
				</div>
			</details>

			<!-- Progressive Disclosure 3: Timing & Label -->
			<details class="otv-ve-disclosure">
				<summary class="otv-ve-disclosure-summary">
					<span class="otv-ve-disclosure-title">{t('editor.inspector.timingLabel')}</span>
					<span class="otv-ve-disclosure-meta">
						<span class="otv-ve-disclosure-value">{clip.startSec.toFixed(1)}s</span>
						<span class="otv-ve-disclosure-chevron"><Icon name="chevron-right" size={13} /></span>
					</span>
				</summary>
				<div class="otv-ve-disclosure-body">
					<div class="otv-ve-field">
						<label class="otv-ve-label" for="ve-clip-name">{t('editor.inspector.clipName')}</label>
						<input
							id="ve-clip-name"
							type="text"
							class="otv-ve-input"
							value={clip.label}
							onfocus={beginText}
							oninput={(e) => {
								beginText();
								editor.patchClip(clip.id, { label: e.currentTarget.value }, false);
							}}
							onblur={endText}
						/>
					</div>

					<div class="otv-ve-field-grid">
						<div class="otv-ve-field">
							<label class="otv-ve-label" for="ve-clip-start"
								>{t('editor.inspector.startTime')} (s)</label
							>
							<input
								id="ve-clip-start"
								type="number"
								step="0.1"
								min="0"
								class="otv-ve-input"
								value={clip.startSec}
								onchange={(e) =>
									editor.patchClip(clip.id, {
										startSec: roundSec(Math.max(0, Number(e.currentTarget.value) || 0)),
									})}
							/>
						</div>

						<div class="otv-ve-field">
							<label class="otv-ve-label" for="ve-clip-dur"
								>{t('editor.inspector.duration')} (s)</label
							>
							<input
								id="ve-clip-dur"
								type="number"
								step="0.1"
								min={MIN_CLIP_DURATION_SEC}
								max={maxClipDur}
								class="otv-ve-input"
								value={clip.durationSec}
								onchange={(e) => {
									const parsed = Number(e.currentTarget.value);
									const nextDur = clampNum(
										Number.isFinite(parsed) ? parsed : MIN_CLIP_DURATION_SEC,
										MIN_CLIP_DURATION_SEC,
										maxClipDur,
									);
									editor.patchClip(clip.id, {
										durationSec: roundSec(nextDur),
										trimEndSec: roundSec(trimStart + nextDur * speed),
									});
								}}
							/>
						</div>
					</div>

					<div class="otv-ve-field-grid">
						<div class="otv-ve-field">
							<label class="otv-ve-label" for="ve-clip-trim-in"
								>{t('editor.inspector.trimIn')} (s)</label
							>
							<input
								id="ve-clip-trim-in"
								type="number"
								step="0.1"
								min="0"
								max={Math.max(0, roundSec(trimEnd - MIN_CLIP_DURATION_SEC))}
								class="otv-ve-input"
								value={trimStart}
								onchange={(e) => {
									const nextIn = clampNum(
										Number(e.currentTarget.value) || 0,
										0,
										Math.max(0, trimEnd - MIN_CLIP_DURATION_SEC),
									);
									const nextDur = Math.max(MIN_CLIP_DURATION_SEC, (trimEnd - nextIn) / speed);
									editor.patchClip(clip.id, {
										trimStartSec: roundSec(nextIn),
										durationSec: roundSec(nextDur),
									});
								}}
							/>
						</div>

						<div class="otv-ve-field">
							<label class="otv-ve-label" for="ve-clip-trim-out"
								>{t('editor.inspector.trimOut')} (s)</label
							>
							<input
								id="ve-clip-trim-out"
								type="number"
								step="0.1"
								min={roundSec(trimStart + MIN_CLIP_DURATION_SEC)}
								max={Math.max(roundSec(trimStart + MIN_CLIP_DURATION_SEC), roundSec(maxSource))}
								class="otv-ve-input"
								value={trimEnd}
								onchange={(e) => {
									const parsed = Number(e.currentTarget.value);
									const nextOut = clampNum(
										Number.isFinite(parsed) ? parsed : trimStart + MIN_CLIP_DURATION_SEC,
										trimStart + MIN_CLIP_DURATION_SEC,
										Math.max(trimStart + MIN_CLIP_DURATION_SEC, maxSource),
									);
									const nextDur = Math.max(MIN_CLIP_DURATION_SEC, (nextOut - trimStart) / speed);
									editor.patchClip(clip.id, {
										trimEndSec: roundSec(nextOut),
										durationSec: roundSec(nextDur),
									});
								}}
							/>
						</div>
					</div>
				</div>
			</details>
		</div>

		{#if isVideo}
			<div class="otv-ve-upscale-cta" data-testid="inspector-upscale">
				<Button
					variant="secondary"
					size="sm"
					onclick={() => editor.openUpscale(clip.id)}
				>
					<Icon name="sparkle" size={13} />
					{t('editor.upscale.button')}
				</Button>
			</div>
		{/if}

		<div class="otv-ve-inspector-footer">
			<Button variant="secondary" size="sm" disabled={!canSplitHere} onclick={() => editor.splitAtPlayhead()}>
				<Icon name="scissors" size={13} />
				{t('editor.split')}
			</Button>
			<Button variant="danger" size="sm" onclick={() => editor.deleteSelection()}>
				<Icon name="trash" size={13} />
				{t('editor.delete')}
			</Button>
		</div>
	</div>
{:else}
	<!-- 4. Empty Selection: Minimal Project Settings -->
	<div class="otv-ve-inspector">
		<div class="otv-ve-inspector-head">
			<div class="otv-ve-inspector-title">
				<Icon name="settings" size={15} />
				<span class="otv-ve-inspector-title-text">{t('editor.inspector.project')}</span>
			</div>
		</div>

		<div class="otv-ve-inspector-body">
			<div class="otv-ve-status-strip">
				<span class="otv-ve-status-text">
					{t('editor.inspector.summary', {
						visual: editor.videoClipCount,
						audio: editor.audioClipCount,
						subs: editor.subtitleCount,
					})}
				</span>
				<span class="otv-ve-pill-badge is-neutral">{editor.totalDuration.toFixed(1)}s</span>
			</div>

			<div class="otv-ve-toggle-list">
				<label class="otv-ve-toggle-row" title={t('editor.inspector.keepClipAudioHint')}>
					<span class="otv-ve-toggle-label-group">
						<input
							type="checkbox"
							checked={timeline.keepClipAudio !== false}
							onchange={(e) => editor.setKeepClipAudio(e.currentTarget.checked)}
						/>
						<span>{t('editor.inspector.keepClipAudio')}</span>
					</span>
				</label>

				<!-- Calliope: opentv's burn checkbox became an Off / Soft / Burned row.
				     Stacked on two lines: the three-way control is too wide to share a
				     292px row with its label (the label collapsed to "Subs" live). -->
				<div
					class="otv-ve-toggle-row subtitles-mode"
					title={t('editor.inspector.subtitlesHint')}
				>
					<span class="otv-ve-toggle-label-group">
						<span>{t('editor.inspector.exportSubtitles')}</span>
						{#if editor.subtitleCount > 0}
							<span class="otv-ve-pill-badge is-neutral">{editor.subtitleCount}</span>
						{/if}
					</span>
					<Segmented
						options={subtitleModeOptions}
						value={editor.subtitleMode}
						label={t('editor.inspector.exportSubtitles')}
						onchange={(mode) => editor.setSubtitleMode(mode)}
					/>
				</div>
			</div>

			<details class="otv-ve-disclosure">
				<summary class="otv-ve-disclosure-summary">
					<span class="otv-ve-disclosure-title">{t('editor.inspector.exportSettings')}</span>
					<span class="otv-ve-disclosure-meta">
						<span class="otv-ve-disclosure-value">
							{timeline.fps} fps · {timeline.resolution.toUpperCase()}
						</span>
						<span class="otv-ve-disclosure-chevron"><Icon name="chevron-right" size={13} /></span>
					</span>
				</summary>
				<div class="otv-ve-disclosure-body">
					<div class="otv-ve-field">
						<span class="otv-ve-label">{t('editor.inspector.outputFps')}</span>
						<div class="otv-ve-pill-grid is-cols-3">
							{#each FPS_CHOICES as fpsVal (fpsVal)}
								<button
									type="button"
									class="otv-editor-toggle"
									aria-pressed={timeline.fps === fpsVal}
									onclick={() => editor.setFps(fpsVal)}
								>
									{fpsVal} fps
								</button>
							{/each}
						</div>
					</div>
				</div>
			</details>

			<p class="otv-ve-inspector-hint">{t('editor.inspector.hint')}</p>
		</div>
	</div>
{/if}

<style>
	/* open-design-ui IconButton replacement (the ported stylesheet ships no
	   icon-button rule): ghost pill for the back-to-settings and mute buttons,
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

	/* open-design-ui Button (ghost, xs) replacement for the pill grids: the
	   ported stylesheet keeps only the `.otv-ve-pill-grid .otv-editor-toggle`
	   background hook. */
	.otv-editor-toggle {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: 100%;
		height: 26px;
		padding: 0 var(--od-space-8);
		border: 1px solid transparent;
		border-radius: var(--otv-radius-pill);
		background: transparent;
		color: var(--otv-text-2);
		cursor: pointer;
		font-family: inherit;
		font-size: var(--od-text-xs);
		font-weight: 500;
		white-space: nowrap;
		transition:
			background 120ms ease,
			color 120ms ease;
	}

	.otv-editor-toggle:hover:not(:disabled) {
		background: var(--otv-nav-hover);
		color: var(--otv-text-1);
	}

	.otv-editor-toggle:focus-visible {
		outline: 2px solid var(--otv-focus);
		outline-offset: 1px;
	}

	.otv-editor-toggle:disabled {
		opacity: 0.4;
		cursor: not-allowed;
	}

	.otv-editor-toggle[aria-pressed='true'] {
		background: color-mix(in srgb, var(--otv-accent) 14%, transparent);
		color: var(--otv-accent);
	}

	/* Subtitle style tile preview: a miniature burned-cue sample over a dark
	   "picture", colored with the same ink constants the preview monitor feeds
	   its `--caption-*` custom properties from. */
	.ve-sub-preview {
		display: flex;
		align-items: flex-end;
		justify-content: center;
		width: 100%;
		height: 28px;
		padding: 3px 2px;
		border-radius: var(--otv-radius-xs);
		background: linear-gradient(160deg, #3a3f5c 0%, #23253a 60%, #16182a 100%);
		overflow: hidden;
	}

	.ve-sub-cue {
		max-width: 100%;
		overflow: hidden;
		padding: 0 4px;
		white-space: nowrap;
		font-size: 10px;
		font-weight: 600;
		line-height: 1.4;
		text-align: center;
		color: var(--ink-white);
	}

	.ve-sub-cue.style-classic {
		background: var(--ink-classic-bar);
	}

	.ve-sub-cue.style-cinema {
		letter-spacing: 0.04em;
		text-shadow: 0 1px 2px var(--ink-black);
	}

	.ve-sub-cue.style-vivid {
		background: var(--ink-vivid-bar);
		color: var(--ink-yellow);
		font-weight: 700;
	}

	/* The subtitle destination row: label (+ count) above a full-width control. */
	.subtitles-mode {
		flex-direction: column;
		align-items: stretch;
		gap: var(--od-space-8);
	}

	.subtitles-mode :global(.segmented) {
		display: flex;
	}

	.subtitles-mode :global(.segmented .seg) {
		flex: 1 1 0;
	}

	.otv-ve-upscale-cta {
		display: flex;
		padding: 0 14px 10px;
	}
</style>

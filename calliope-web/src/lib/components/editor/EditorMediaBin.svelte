<!--
	Ported from nexu-io/opentv web/src/components/workbenches/videoeditor/VideoEditorWorkbench.tsx (Apache-2.0).
-->
<script lang="ts">
	/**
	 * The left media bin: three line tabs (Clips / Assets / Subtitles), the
	 * "Add to <track>" banner, per-kind media cards with an Add button, the
	 * hidden multi-file upload input (Assets tab), and the subtitle cue list
	 * (click seeks to the cue, header button deletes it).
	 *
	 * React → Svelte mapping: opentv's Tabs/TabList/TabTrigger became a native
	 * `role="tablist"` row styled in the scoped block below; the canvas-node tab
	 * became the "Clips" tab of rendered project clips; the "on timeline" badge
	 * keys on `clipId` (Clips) or `assetPath` (Assets); the "Add" button guards
	 * against the active media target instead of trusting the store's toast.
	 */
	import { assetUrl } from '$lib/api';
	import Button from '$lib/components/ui/Button.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import type { IconName } from '$lib/components/ui/icons';
	import type { EditorStore, MediaBinItem, MediaBinTab } from '$lib/editor/editorStore.svelte';
	import { formatTimecode, matchesMediaTarget, type MediaTarget } from '$lib/editor/timelineUtils';
	import type { EditorSubtitleItem } from '$lib/editor/types';
	import { t } from '$lib/i18n.svelte';

	interface Props {
		editor: EditorStore;
		/** Tab "Clips": the project's rendered clips (+ older takes). */
		clips: MediaBinItem[];
		/** Tab "Assets": project media, Library uploads, Build Scene captures. */
		assets: MediaBinItem[];
		uploading?: boolean;
		onUpload: (files: FileList) => Promise<void>;
		/** "From Script": re-import the script dialogue as cues. */
		onImportScript: () => void;
	}

	let { editor, clips, assets, uploading = false, onUpload, onImportScript }: Props = $props();

	// ── derived document views ──────────────────────────────────────────────

	const timeline = $derived(editor.timeline);
	const mediaTarget = $derived(editor.mediaTarget);
	const visibleClips = $derived(
		clips.filter((item) => matchesMediaTarget(item.kind, mediaTarget)),
	);
	const visibleAssets = $derived(
		assets.filter((item) => matchesMediaTarget(item.kind, mediaTarget)),
	);
	const sortedSubtitles = $derived([...timeline.subtitles].sort((a, b) => a.startSec - b.startSec));

	/** Timeline clips standing for a rendered project clip (Clips-tab badge). */
	const timelineClipIds = $derived(
		new Set(timeline.clips.map((c) => c.clipId).filter((id): id is number => id !== undefined)),
	);
	/** Timeline clips using an asset path (Assets-tab badge). */
	const timelineAssetPaths = $derived(new Set(timeline.clips.map((c) => c.assetPath)));

	const TABS: ReadonlyArray<{ id: MediaBinTab; labelKey: string; icon: IconName }> = [
		{ id: 'clips', labelKey: 'editor.bin.clips', icon: 'film' },
		{ id: 'assets', labelKey: 'editor.bin.assets', icon: 'image' },
		{ id: 'subtitles', labelKey: 'editor.bin.subtitles', icon: 'subtitles' },
	];

	// ── helpers ─────────────────────────────────────────────────────────────

	function targetLabel(target: MediaTarget): string {
		if (target === 'video') return t('editor.trackVideo');
		if (target === 'audio-vo') return t('editor.trackVoiceover');
		return t('editor.trackBgmSfx');
	}

	/** Audio shows its role when known (voice / BGM / SFX), else the kind label. */
	function kindLabel(item: MediaBinItem): string {
		if (item.kind === 'audio') {
			if (item.role === 'bgm') return t('editor.role.bgm');
			if (item.role === 'sfx') return t('editor.role.sfx');
			if (item.role === 'voiceover') return t('editor.role.voice');
			return t('editor.kind.audio');
		}
		return item.kind === 'video' ? t('editor.kind.video') : t('editor.kind.image');
	}

	function onTimeline(item: MediaBinItem): boolean {
		if (editor.binTab === 'clips') {
			return item.clipId !== undefined && timelineClipIds.has(item.clipId);
		}
		return timelineAssetPaths.has(item.path);
	}

	/** Images use their thumbnail; videos fall back to the media's 0.1 s frame. */
	function thumbSrc(item: MediaBinItem): string | null {
		if (item.thumbnailUrl) return item.thumbnailUrl;
		if (item.kind !== 'video') return null;
		const url = assetUrl(item.path);
		return url ? `${url}#t=0.1` : null;
	}

	function acceptFor(target: MediaTarget | null): string {
		if (target === 'video') return 'video/*,image/*';
		if (target === 'audio-vo' || target === 'audio-bgm') return 'audio/*';
		return 'video/*,image/*,audio/*';
	}

	// ── upload ──────────────────────────────────────────────────────────────

	let fileInputEl: HTMLInputElement | null = $state(null);

	async function handleUpload(event: Event): Promise<void> {
		const input = event.currentTarget as HTMLInputElement;
		const files = input.files;
		if (!files || files.length === 0) return;
		try {
			await onUpload(files);
		} finally {
			// Clear so picking the same file again still fires change.
			input.value = '';
		}
	}

	// ── subtitle cues ───────────────────────────────────────────────────────

	function selectCue(cueId: string, startSec: number): void {
		editor.playing = false;
		editor.seek(startSec);
		editor.selectSubtitle(cueId);
	}

	function selectCueByKey(event: KeyboardEvent, cue: EditorSubtitleItem): void {
		if (event.key === 'Enter' || event.key === ' ') {
			event.preventDefault();
			editor.seek(cue.startSec);
			editor.selectSubtitle(cue.id);
		}
	}

	function deleteCue(event: MouseEvent, cueId: string): void {
		event.stopPropagation();
		editor.selectSubtitle(cueId);
		editor.deleteSelection();
	}
</script>

<div class="otv-ve-bin-tabs">
	<div class="otv-ve-bin-tablist" role="tablist">
		{#each TABS as tab (tab.id)}
			<button
				type="button"
				role="tab"
				id="ve-bin-tab-{tab.id}"
				aria-selected={editor.binTab === tab.id}
				aria-controls="ve-bin-panel-{tab.id}"
				onclick={() => editor.setBinTab(tab.id)}
			>
				<Icon name={tab.icon} size={13} />
				<span>{t(tab.labelKey)}</span>
			</button>
		{/each}
	</div>

	{#if mediaTarget}
		<div class="otv-ve-media-target">
			<span role="status">{t('editor.bin.addTarget', { target: targetLabel(mediaTarget) })}</span>
			<button
				type="button"
				class="otv-ve-tb-btn"
				aria-label={t('editor.bin.clearTarget')}
				title={t('editor.bin.clearTarget')}
				onclick={() => (editor.mediaTarget = null)}
			>
				<Icon name="close" size={14} />
			</button>
		</div>
	{/if}

	{#snippet mediaCard(item: MediaBinItem)}
		{@const thumb = thumbSrc(item)}
		{@const mismatch = mediaTarget !== null && !matchesMediaTarget(item.kind, mediaTarget)}
		<div class="otv-ve-media-card">
			<div class="otv-ve-media-thumb">
				{#if item.kind === 'image' && thumb}
					<img src={thumb} alt={item.label} />
				{:else if item.kind === 'video' && thumb}
					<video src={thumb} muted playsinline preload="metadata"></video>
				{:else if item.kind === 'audio'}
					<Icon name="music" size={18} />
				{:else}
					<Icon name={item.kind === 'video' ? 'film' : 'image'} size={18} />
				{/if}
				{#if onTimeline(item)}
					<!-- A corner check instead of opentv's text pill: in a 280px bin the
					     "On timeline" pill starved the clip name down to "#…" (observed live). -->
					<span
						class="on-timeline"
						role="img"
						title={t('editor.bin.onTimeline')}
						aria-label={t('editor.bin.onTimeline')}
					>
						<Icon name="check" size={9} />
					</span>
				{/if}
			</div>
			<div class="otv-ve-media-meta">
				<div class="otv-ve-media-name-row">
					<span class="otv-ve-media-name" title={item.label}>{item.label}</span>
				</div>
				<span class="otv-ve-media-sub">
					{kindLabel(item)}
					{#if item.durationSec && item.durationSec > 0}
						<span class="otv-ve-pill-badge is-neutral">{item.durationSec.toFixed(1)}s</span>
					{/if}
				</span>
			</div>
			<Button
				variant="secondary"
				size="sm"
				disabled={mismatch}
				title={mismatch && mediaTarget
					? t('editor.mediaTargetMismatch', { target: targetLabel(mediaTarget) })
					: undefined}
				onclick={() => editor.addMedia(item)}
			>
				<Icon name="plus" size={12} />
				<span>{t('editor.add')}</span>
			</Button>
		</div>
	{/snippet}

	{#if editor.binTab === 'clips'}
		<div
			class="otv-ve-bin-panel"
			role="tabpanel"
			id="ve-bin-panel-clips"
			aria-labelledby="ve-bin-tab-clips"
		>
			<div class="otv-ve-bin-scroll">
				{#if visibleClips.length === 0}
					<div class="otv-ve-bin-empty">
						<Icon name="film" size={22} />
						<span>{t('editor.bin.emptyClips')}</span>
					</div>
				{:else}
					<div class="otv-ve-media-list">
						{#each visibleClips as item (item.id)}
							{@render mediaCard(item)}
						{/each}
					</div>
				{/if}
			</div>
		</div>
	{:else if editor.binTab === 'assets'}
		<div
			class="otv-ve-bin-panel"
			role="tabpanel"
			id="ve-bin-panel-assets"
			aria-labelledby="ve-bin-tab-assets"
		>
			<div class="otv-ve-bin-actions">
				<input
					bind:this={fileInputEl}
					type="file"
					multiple
					accept={acceptFor(mediaTarget)}
					class="otv-ve-hidden-input"
					onchange={(e) => void handleUpload(e)}
				/>
				<div class="otv-ve-full-btn">
					<Button
						variant="secondary"
						size="sm"
						loading={uploading}
						onclick={() => fileInputEl?.click()}
					>
						<Icon name="upload" size={13} />
						<span>{uploading ? t('editor.uploading') : t('editor.bin.upload')}</span>
					</Button>
				</div>
			</div>
			<div class="otv-ve-bin-scroll">
				{#if visibleAssets.length === 0}
					<div class="otv-ve-bin-empty">
						<Icon name="image" size={22} />
						<span>{t('editor.bin.emptyAssets')}</span>
					</div>
				{:else}
					<div class="otv-ve-media-list">
						{#each visibleAssets as item (item.id)}
							{@render mediaCard(item)}
						{/each}
					</div>
				{/if}
			</div>
		</div>
	{:else}
		<div
			class="otv-ve-bin-panel"
			role="tabpanel"
			id="ve-bin-panel-subtitles"
			aria-labelledby="ve-bin-tab-subtitles"
		>
			<div class="otv-ve-bin-actions otv-ve-bin-actions-row">
				<Button variant="secondary" size="sm" onclick={() => editor.addSubtitle()}>
					<Icon name="plus" size={12} />
					<span>{t('editor.addSubtitle')}</span>
				</Button>
				<Button variant="secondary" size="sm" onclick={onImportScript}>
					<Icon name="subtitles" size={12} />
					<span>{t('editor.fromScript')}</span>
				</Button>
			</div>
			<div class="otv-ve-bin-scroll">
				{#if sortedSubtitles.length === 0}
					<div class="otv-ve-bin-empty">
						<Icon name="subtitles" size={22} />
						<span>{t('editor.noSubtitles')}</span>
					</div>
				{:else}
					<div class="otv-ve-sub-list">
						{#each sortedSubtitles as cue (cue.id)}
							{@const isSel =
								editor.selection?.kind === 'subtitle' && editor.selection.id === cue.id}
							<div
								role="button"
								tabindex="0"
								class="otv-ve-sub-cue-card"
								class:is-selected={isSel}
								onclick={() => selectCue(cue.id, cue.startSec)}
								onkeydown={(e) => selectCueByKey(e, cue)}
							>
								<div class="otv-ve-sub-cue-head">
									<span class="otv-ve-sub-cue-time">
										{formatTimecode(cue.startSec, timeline.fps)} –
										{formatTimecode(cue.endSec, timeline.fps)}
									</span>
									<button
										type="button"
										class="otv-ve-tb-btn"
										aria-label={t('editor.delete')}
										title={t('editor.delete')}
										onclick={(e) => deleteCue(e, cue.id)}
									>
										<Icon name="trash" size={12} />
									</button>
								</div>
								<p class="otv-ve-sub-cue-text">
									{cue.text.trim() || t('editor.inspector.subtitlePlaceholder')}
								</p>
							</div>
						{/each}
					</div>
				{/if}
			</div>
		</div>
	{/if}
</div>

<style>
	/* open-design-ui Tabs replacement: a line-variant tab row on the tablist's
	   bottom border, active tab marked by the accent underline (aria-selected). */
	.otv-ve-bin-tablist {
		display: flex;
		align-items: stretch;
		gap: var(--od-space-2);
	}

	/* Tabs may shrink (label ellipsizes) instead of overflowing the 280px bin. */
	.otv-ve-bin-tablist [role='tab'] {
		flex: 1 1 auto;
		min-width: 0;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: var(--od-space-4);
		height: 100%;
		min-height: 42px;
		padding: 0 var(--od-space-4);
		border: none;
		border-bottom: 2px solid transparent;
		background: transparent;
		color: var(--otv-text-3);
		font-family: inherit;
		font-size: var(--od-text-sm);
		white-space: nowrap;
		cursor: pointer;
		transition:
			color 120ms ease,
			border-color 120ms ease,
			background 120ms ease;
	}

	.otv-ve-bin-tablist [role='tab'] span {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.otv-ve-bin-tablist [role='tab'] :global(.icon) {
		flex-shrink: 0;
	}

	.otv-ve-bin-tablist [role='tab']:hover {
		background: var(--otv-nav-hover);
		color: var(--otv-text-1);
	}

	.otv-ve-bin-tablist [role='tab']:focus-visible {
		outline: 2px solid var(--otv-focus);
		outline-offset: -2px;
	}

	.otv-ve-bin-tablist [role='tab'][aria-selected='true'] {
		color: var(--otv-text-1);
		border-bottom-color: var(--otv-accent);
	}

	/* The sub line carries a mono duration pill: align text + pill on one row. */
	.otv-ve-media-sub {
		display: inline-flex;
		align-items: center;
		gap: var(--od-space-6);
		min-width: 0;
	}

	/* The on-timeline check sits on the thumbnail's corner. */
	.otv-ve-media-thumb {
		position: relative;
	}

	.on-timeline {
		position: absolute;
		right: 2px;
		bottom: 2px;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: 15px;
		height: 15px;
		border-radius: 50%;
		background: var(--otv-accent-text);
		color: #07130b;
		box-shadow: 0 0 0 1.5px var(--otv-inset);
	}

	/* open-design-ui IconButton replacement (the ported stylesheet ships no
	   icon-button rule): ghost pill used by the banner close + cue delete. */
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

	/* Button has no class prop: stretch its rendered .btn inside the wrapper. */
	.otv-ve-full-btn :global(.btn) {
		width: 100%;
	}
</style>

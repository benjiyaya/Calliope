<!--
	Video editor workbench shell — ported from nexu-io/opentv
	web/src/components/workbenches/videoeditor/VideoEditorWorkbench.tsx (Apache-2.0).

	Layout: 52px header · media bin | monitor | inspector · resizable timeline.
	All document state lives in the EditorStore; the panels are thin views.
	Calliope: the cut is project-scoped (opentv keeps one per canvas node) and
	strings go through t() instead of inline zh/en ternaries.
-->
<script lang="ts">
	import './video-editor.css';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Segmented from '$lib/components/ui/Segmented.svelte';
	import ImageLightbox from '$lib/components/ImageLightbox.svelte';
	import EditorMediaBin from './EditorMediaBin.svelte';
	import EditorPreviewMonitor from './EditorPreviewMonitor.svelte';
	import EditorInspector from './EditorInspector.svelte';
	import EditorTimeline from './EditorTimeline.svelte';
	import EditorSaveStatus from './EditorSaveStatus.svelte';
	import UpscaleDialog from './UpscaleDialog.svelte';
	import { t } from '$lib/i18n.svelte';
	import { progressFor } from '$lib/jobProgress';
	import { clampNum } from '$lib/editor/timelineUtils';
	import {
		ASPECT_OPTIONS,
		RESOLUTION_OPTIONS,
		type EditorStore,
		type MediaBinItem,
	} from '$lib/editor/editorStore.svelte';
	import type { EditorAspectRatio, EditorResolution } from '$lib/editor/types';

	interface Props {
		editor: EditorStore;
		projectTitle: string;
		/** Media bin tab "Clips": the project's rendered clips. */
		clips: MediaBinItem[];
		/** Media bin tab "Assets": project media, Library uploads, stage captures. */
		assets: MediaBinItem[];
		uploading?: boolean;
		onUpload: (files: FileList) => Promise<void>;
		/** "From Script": re-import the script dialogue as cues. */
		onImportScript: () => void;
		onClose: () => void;
	}

	let {
		editor,
		projectTitle,
		clips,
		assets,
		uploading = false,
		onUpload,
		onImportScript,
		onClose,
	}: Props = $props();

	const aspectOptions = ASPECT_OPTIONS.map((value) => ({ value, label: value }));
	const resolutionOptions = RESOLUTION_OPTIONS.map((value) => ({
		value,
		label: value === '1080p' ? '1080P' : '720P',
	}));

	const timeline = $derived(editor.timeline);

	// ── export button state ──────────────────────────────────────────────

	const exportProgress = $derived(
		editor.exporting && editor.exportJob ? progressFor(editor.exportJob.id) : undefined,
	);
	const exportLabel = $derived.by(() => {
		if (!editor.exporting) return t('editor.downloadVideo');
		const percent = exportProgress?.progress;
		if (percent == null) return t('editor.exporting');
		if (percent >= 95) return `${Math.round(percent)}%`;
		return `${Math.round(percent)}%`;
	});

	function slug(title: string): string {
		return (
			title
				.toLowerCase()
				.replace(/[^a-z0-9\u4e00-\u9fff]+/gi, '-')
				.replace(/^-+|-+$/g, '')
				.slice(0, 60) || 'calliope-cut'
		);
	}

	// ── preview lightbox (the last export) ───────────────────────────────

	let previewCut = $state(false);

	// ── timeline height (drag the handle above the timeline) ─────────────

	let resizing = $state(false);

	function maxTimelineHeight(): number {
		if (typeof window === 'undefined') return 520;
		return Math.min(520, Math.max(260, window.innerHeight - 240));
	}

	function startResize(event: PointerEvent) {
		if (event.button !== 0) return;
		event.preventDefault();
		resizing = true;
		const startY = event.clientY;
		const startHeight = editor.timelineHeight;
		document.body.style.userSelect = 'none';
		const onMove = (ev: PointerEvent) => {
			editor.timelineHeight = clampNum(
				startHeight + (startY - ev.clientY),
				220,
				maxTimelineHeight(),
			);
		};
		const onUp = () => {
			resizing = false;
			document.body.style.userSelect = '';
			window.removeEventListener('pointermove', onMove);
			window.removeEventListener('pointerup', onUp);
		};
		window.addEventListener('pointermove', onMove);
		window.addEventListener('pointerup', onUp);
	}

	// ── close: never lose the last edit ──────────────────────────────────

	let closing = $state(false);

	async function requestClose() {
		if (closing) return;
		closing = true;
		try {
			await editor.flushSave();
		} catch {
			// The save-status pill keeps the Retry button; stay open.
			return;
		} finally {
			closing = false;
		}
		onClose();
	}

	// ── keyboard map (opentv VideoEditorWorkbench.tsx:385-489) ───────────
	// Zoom keys (Cmd/Ctrl = / - / 0) live in the timeline component.

	function isTypingTarget(target: EventTarget | null): boolean {
		const el = target as HTMLElement | null;
		if (!el || !el.tagName) return false;
		const tag = el.tagName;
		return (
			tag === 'INPUT' ||
			tag === 'TEXTAREA' ||
			tag === 'SELECT' ||
			el.isContentEditable ||
			// An open <details> disclosure or a focused button keeps its own keys.
			(el.closest?.('[role="dialog"], [role="menu"]') ?? null) !== null
		);
	}

	function onKeyDown(event: KeyboardEvent) {
		if (isTypingTarget(event.target)) return;
		const mod = event.metaKey || event.ctrlKey;
		const key = event.key;
		if (mod && (key === 'z' || key === 'Z')) {
			event.preventDefault();
			if (event.shiftKey) editor.redo();
			else editor.undo();
			return;
		}
		if (mod && (key === 'y' || key === 'Y')) {
			event.preventDefault();
			editor.redo();
			return;
		}
		if (mod || event.altKey) return;
		if (key === 'Escape') {
			event.preventDefault();
			void requestClose();
		} else if (key === ' ') {
			event.preventDefault();
			editor.togglePlay();
		} else if (key === 's' || key === 'S') {
			event.preventDefault();
			editor.splitAtPlayhead();
		} else if (key === 'Delete' || key === 'Backspace') {
			event.preventDefault();
			editor.deleteSelection();
		} else if (key === 'ArrowLeft') {
			event.preventDefault();
			editor.nudge(-0.1);
		} else if (key === 'ArrowRight') {
			event.preventDefault();
			editor.nudge(0.1);
		}
	}
</script>

<svelte:window onkeydown={onKeyDown} />

<div class="otv-ve-overlay" role="application" aria-label={t('editor.title')}>
	<header class="otv-ve-header">
		<div class="otv-ve-header-left">
			<button
				type="button"
				class="ve-icon-btn"
				title={t('editor.close')}
				aria-label={t('editor.close')}
				onclick={() => void requestClose()}
			>
				<Icon name="close" size={16} />
			</button>
			<span class="otv-ve-header-sep"></span>
			<span class="otv-ve-node-badge" title={projectTitle}>{projectTitle}</span>
		</div>

		<div class="otv-ve-header-center">
			<div class="otv-ve-seg-group seg-plain">
				<Segmented
					options={aspectOptions}
					value={timeline.aspectRatio}
					label={t('editor.title')}
					onchange={(value) => editor.setAspectRatio(value as EditorAspectRatio)}
				/>
			</div>
			<div class="otv-ve-seg-group seg-plain">
				<Segmented
					options={resolutionOptions}
					value={timeline.resolution}
					label={t('editor.inspector.exportSettings')}
					onchange={(value) => editor.setResolution(value as EditorResolution)}
				/>
			</div>
		</div>

		<div class="otv-ve-header-right">
			<EditorSaveStatus {editor} />
			{#if editor.lastDownloadUrl}
				<Button variant="secondary" size="sm" onclick={() => (previewCut = true)}>
					<Icon name="film" size={14} /> {t('editor.previewCut')}
				</Button>
			{/if}
			{#if editor.exporting}
				<Button variant="ghost" size="sm" onclick={() => void editor.cancelExport()}>
					<Icon name="close" size={14} /> {t('editor.cancelExport')}
				</Button>
			{/if}
			<Button
				variant="primary"
				size="sm"
				disabled={editor.exporting || editor.videoClipCount === 0}
				title={editor.videoClipCount === 0 ? t('editor.noVideoClips') : undefined}
				onclick={() => void editor.exportCut(slug(projectTitle))}
			>
				<Icon name="download" size={14} /> {exportLabel}
			</Button>
		</div>
	</header>
	{#if editor.exporting}
		<div class="otv-ve-render-progress" aria-hidden="true">
			<div
				class="otv-ve-render-progress-bar"
				style:width="{Math.max(4, exportProgress?.progress ?? 0)}%"
			></div>
		</div>
	{/if}

	<div class="otv-ve-main">
		<aside class="otv-ve-bin">
			<EditorMediaBin {editor} {clips} {assets} {uploading} {onUpload} {onImportScript} />
		</aside>
		<main class="otv-ve-center">
			<EditorPreviewMonitor {editor} />
		</main>
		<aside class="otv-ve-right">
			<EditorInspector {editor} />
		</aside>
	</div>

	<section class="otv-ve-bottom" class:dragging={resizing} style:height="{editor.timelineHeight}px">
		<div
			class="otv-ve-resize-handle"
			role="separator"
			aria-orientation="horizontal"
			aria-label={t('editor.resizeTimeline')}
			onpointerdown={startResize}
		></div>
		{#if editor.videoOverlaps > 0}
			<p class="ve-overlaps" role="status">
				<Icon name="alert" size={12} />
				{t('editor.overlapsHint', { n: editor.videoOverlaps })}
			</p>
		{/if}
		<EditorTimeline {editor} />
	</section>
</div>

{#if previewCut && editor.lastDownloadUrl}
	<ImageLightbox
		src={editor.lastDownloadUrl}
		kind="video"
		alt={projectTitle}
		caption={`${timeline.aspectRatio} · ${timeline.resolution} · ${timeline.fps}fps`}
		onClose={() => (previewCut = false)}
	/>
{/if}

{#if editor.upscaleTarget}
	{#key editor.upscaleTarget.path}
		<UpscaleDialog {editor} />
	{/key}
{/if}

<style>
	/* The ported stylesheet targets open-design-ui buttons; Calliope's header
	   controls are styled here on top of its layout classes. */
	.ve-icon-btn {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: 28px;
		height: 28px;
		border: 1px solid transparent;
		border-radius: var(--otv-radius-pill);
		background: transparent;
		color: var(--otv-text-2);
		cursor: pointer;
	}
	.ve-icon-btn:hover {
		background: var(--otv-nav-hover);
		color: var(--otv-text-1);
	}
	.ve-icon-btn:focus-visible {
		outline: 2px solid var(--otv-focus);
		outline-offset: 1px;
	}
	:global(.otv-ve-header .seg-plain) {
		background: transparent;
		padding: 0;
	}
	:global(.otv-ve-bottom) {
		position: relative;
		display: flex;
		flex-direction: column;
		min-height: 220px;
	}
	:global(.otv-ve-bottom.dragging) {
		user-select: none;
	}
	.ve-overlaps {
		display: flex;
		align-items: center;
		gap: 6px;
		margin: 0;
		padding: 4px 12px 0;
		font-size: 11px;
		color: var(--otv-warning);
		flex-shrink: 0;
	}
</style>

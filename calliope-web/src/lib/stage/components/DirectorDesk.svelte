<script lang="ts">
	import '$lib/stage/director-desk.css';
	import { untrack } from 'svelte';
	import { t } from '$lib/i18n.svelte';
	import { toast } from '$lib/toast';
	import ImageLightbox from '$lib/components/ImageLightbox.svelte';
	import { blobToDataUrl, postStageArtifact, resolveStageNodeId } from '$lib/stage/canvasSync';
	import type { StageCapture } from '$lib/stage/api';
	import { cameraFov, type StageStore } from '$lib/stage/stageStore.svelte';
	import type { Stage3DCameraPose } from '$lib/stage/stageEngine';
	import type { Stage3DCameraPin } from '$lib/stage/types';
	import StageDrawer, { type StageTab } from './StageDrawer.svelte';
	import StageInspector from './StageInspector.svelte';
	import StageViewport from './StageViewport.svelte';

	interface Props {
		store: StageStore;
		/** Send the prompt bar text to the agent chat (the page owns the composer). */
		onask?: (prompt: string) => void;
		/** Run once after the stage loads (a canvas card's Sync / Record shortcut). */
		initialAction?: 'sync' | 'record' | null;
		/** When the stage was opened from a canvas card, a link back to that canvas. */
		backHref?: string | null;
	}

	let { store, onask, initialAction = null, backHref = null }: Props = $props();

	let actionRun = false;

	$effect(() => {
		if (actionRun || !initialAction || !store.loaded || !viewport) return;
		actionRun = true;
		const action = initialAction;
		// Let the engine settle on the loaded stage (actors/cameras queued this tick).
		setTimeout(() => {
			if (action === 'sync') void handleSyncAllCams();
			else if (action === 'record') void handleRecordAB();
		}, 400);
	});

	let viewport = $state<ReturnType<typeof StageViewport> | null>(null);
	let leftOpen = $state(true);
	let leftTab = $state<StageTab>('scene');
	let promptText = $state('');
	let fileModel: HTMLInputElement | undefined = $state();
	let fileBackdrop: HTMLInputElement | undefined = $state();
	let lightbox = $state<{ src: string; kind: 'image' | 'video'; caption: string } | null>(null);
	let pollBusy = false;
	let syncedComp = -1;

	const busy = $derived(store.captureBusy || store.syncing || store.recording);

	const RAIL: Array<{ id: StageTab; glyph: string; key: string }> = [
		{ id: 'scene', glyph: 'M2 4h12M2 8h12M2 12h12', key: 'stage.tab.scene' },
		{ id: 'actors', glyph: 'M8 3a2.5 2.5 0 100 5 2.5 2.5 0 000-5zM3 13c0-3 2.2-4 5-4s5 1 5 4', key: 'stage.tab.actors' },
		{ id: 'cameras', glyph: 'M2 5h8a1 1 0 011 1v4a1 1 0 01-1 1H2a1 1 0 01-1-1V6a1 1 0 011-1zM11 8l3-2v4l-3-2z', key: 'stage.tab.cameras' },
		{ id: 'props', glyph: 'M8 2l5 3v6l-5 3-5-3V5zM3 5l5 3 5-3M8 8v6', key: 'stage.tab.props' },
		{ id: 'lighting', glyph: 'M8 5a3 3 0 100 6 3 3 0 000-6zM8 1v2M8 13v2M1 8h2M13 8h2M3 3l1.5 1.5M11.5 11.5L13 13M13 3l-1.5 1.5M4.5 11.5L3 13', key: 'stage.tab.lighting' },
		{ id: 'motion', glyph: 'M8 2l4.5 5.5L8 13l-4.5-5.5z', key: 'stage.tab.motion' },
		{ id: 'snaps', glyph: 'M2 3h12v10H2zM5 10l2.5-2.5L10 10l1.5-1.5L13 10M5.5 6a1 1 0 100 .01', key: 'stage.tab.snaps' },
	];

	function railCount(id: StageTab): number | null {
		if (id === 'actors') return store.doc.actors.length;
		if (id === 'cameras') return store.doc.cameras.length;
		if (id === 'props') return (store.doc.props ?? []).length;
		if (id === 'snaps') return store.captures.length;
		return null;
	}

	function cameraPose(cam: Stage3DCameraPin): Stage3DCameraPose {
		return { position: [...cam.position], target: [...cam.target], fov: cameraFov(cam) };
	}

	function selectTab(id: StageTab) {
		if (leftOpen && leftTab === id) leftOpen = false;
		else {
			leftTab = id;
			leftOpen = true;
		}
	}

	// ── prompt sync + capture-request polling ────────────────────

	$effect(() => {
		const id = store.compositionId;
		if (id != null && id !== syncedComp) {
			syncedComp = id;
			promptText = untrack(() => store.doc.scenePrompt ?? '');
		}
	});

	$effect(() => {
		if (!store.loaded || store.compositionId == null) return;
		const timer = setInterval(() => {
			void pollCaptureRequest();
		}, 1300);
		return () => clearInterval(timer);
	});

	async function pollCaptureRequest() {
		if (pollBusy || busy) return;
		pollBusy = true;
		try {
			const req = await store.pollCaptureRequest();
			if (req) await fulfillRemote(req);
		} catch {
			/* transient poll error — retry next tick */
		} finally {
			pollBusy = false;
		}
	}

	async function fulfillRemote(req: Record<string, unknown>) {
		const kind = req.kind === 'video' ? 'video' : 'image';
		const cameraId = typeof req.cameraId === 'string' ? req.cameraId : store.activeCamera?.id;
		const cam = store.doc.cameras.find((c) => c.id === cameraId) ?? store.activeCamera;
		if (!cam) return;
		if (kind === 'video') await handleRecordAB(cam.id);
		else await captureCamera(cam);
	}

	// ── capture / sync / record ──────────────────────────────────

	async function captureCamera(cam: Stage3DCameraPin, postToCanvas = true) {
		const vp = viewport;
		if (!vp || store.captureBusy) return;
		store.captureBusy = true;
		try {
			const blob = await vp.captureView({
				pose: cameraPose(cam),
				aspectRatio: cam.aspectRatio ?? '16:9',
				hideHelpers: true,
			});
			if (!blob) {
				toast.error(t('stage.captureFailed'));
				return;
			}
			const dataUrl = await blobToDataUrl(blob);
			const saved = await store.addCaptureFromDataUrl(dataUrl, cam.label, { cameraId: cam.id });
			if (!saved?.file_path) {
				toast.error(t('stage.captureSaveFailed'));
				return;
			}
			if (postToCanvas && store.canvasId != null && store.compositionId != null) {
				const stageNodeId = await resolveStageNodeId(store.canvasId, store.compositionId);
				if (stageNodeId != null) {
					const nodeId = await postStageArtifact(store.canvasId, stageNodeId, {
						kind: 'image',
						title: `${cam.label} · ${store.title}`,
						artifactPath: saved.file_path,
						dstRole: 'image',
					});
					if (nodeId != null) store.updateCamera(cam.id, { linkedNodeId: nodeId });
				}
			}
			toast.success(t('stage.captureSaved'));
		} finally {
			store.captureBusy = false;
		}
	}

	async function handleSyncAllCams() {
		const vp = viewport;
		if (!vp || store.syncing || store.recording) return;
		store.syncing = true;
		let done = 0;
		try {
			const canvasId = store.canvasId;
			const stageNodeId =
				canvasId != null && store.compositionId != null
					? await resolveStageNodeId(canvasId, store.compositionId)
					: null;
			for (const cam of store.doc.cameras) {
				const blob = await vp.captureView({
					pose: cameraPose(cam),
					aspectRatio: cam.aspectRatio ?? '16:9',
					hideHelpers: true,
				});
				if (!blob) continue;
				const dataUrl = await blobToDataUrl(blob);
				const saved = await store.addCaptureFromDataUrl(dataUrl, cam.label, { cameraId: cam.id });
				if (!saved?.file_path) continue;
				done += 1;
				if (canvasId != null) {
					const nodeId = await postStageArtifact(canvasId, stageNodeId, {
						kind: 'image',
						title: `${cam.label} · ${store.title}`,
						artifactPath: saved.file_path,
						dstRole: 'image',
					});
					if (nodeId != null) store.updateCamera(cam.id, { linkedNodeId: nodeId });
				}
				await new Promise((r) => setTimeout(r, 60));
			}
			toast.success(t('stage.syncedCams', { n: done }));
		} finally {
			store.syncing = false;
		}
	}

	async function handleRecordAB(requestedCameraId?: string) {
		const vp = viewport;
		if (!vp || store.recording) return;
		const start = store.startCamera;
		const end = store.doc.cameras.length >= 2 ? store.endCamera : start;
		if (!start || !end) return;
		store.recording = true;
		try {
			const aspect = store.activeCamera?.aspectRatio ?? '16:9';
			const recorded = await vp.recordCameraMove(cameraPose(start), cameraPose(end), aspect, 2800);
			if (!recorded) {
				toast.error(t('stage.recordFailed'));
				return;
			}
			const dataUrl = await blobToDataUrl(recorded.blob);
			const label = t('stage.abRecordingLabel', { from: start.label, to: end.label });
			const saved = await store.addCaptureFromDataUrl(dataUrl, label, {
				cameraId: requestedCameraId ?? start.id,
			});
			if (!saved?.file_path) {
				toast.error(t('stage.captureSaveFailed'));
				return;
			}
			if (store.canvasId != null && store.compositionId != null) {
				const stageNodeId = await resolveStageNodeId(store.canvasId, store.compositionId);
				await postStageArtifact(store.canvasId, stageNodeId, {
					kind: 'video',
					title: label,
					artifactPath: saved.file_path,
					dstRole: 'video',
				});
			}
			toast.success(t('stage.abRecorded'));
		} finally {
			store.recording = false;
		}
	}

	async function handleRecordMotion() {
		const vp = viewport;
		if (!vp || store.recording) return;
		store.recording = true;
		try {
			const aspect = store.activeCamera?.aspectRatio ?? '16:9';
			const duration = store.motion.durationSec;
			const recorded = await vp.recordMotion(duration, aspect, (time) => ({
				actors: vp.sampleActorsAt(time),
				camera: vp.sampleCameraAt(time),
			}));
			if (!recorded) {
				toast.error(t('stage.recordFailed'));
				return;
			}
			const dataUrl = await blobToDataUrl(recorded.blob);
			const label = t('stage.motionRecordingLabel', { n: duration.toFixed(1) });
			const saved = await store.addCaptureFromDataUrl(dataUrl, label, {
				cameraId: store.activeCamera?.id,
			});
			if (!saved?.file_path) {
				toast.error(t('stage.captureSaveFailed'));
				return;
			}
			if (store.canvasId != null && store.compositionId != null) {
				const stageNodeId = await resolveStageNodeId(store.canvasId, store.compositionId);
				await postStageArtifact(store.canvasId, stageNodeId, {
					kind: 'video',
					title: label,
					artifactPath: saved.file_path,
					dstRole: 'video',
				});
			}
			toast.success(t('stage.abRecorded'));
		} finally {
			store.recording = false;
		}
	}

	// ── camera helpers ──────────────────────────────────────────

	function handleAddCameraFromView() {
		const pose = viewport?.getPose();
		if (!pose) return;
		store.addCameraFromView(pose);
	}

	function handleOverwriteCamera(cameraId: string) {
		const pose = viewport?.getPose();
		if (!pose) return;
		store.overwriteCameraWithView(cameraId, pose);
		toast.success(t('stage.cameraOverwritten'));
	}

	async function handlePreviewAB() {
		const vp = viewport;
		const start = store.startCamera;
		const end = store.endCamera;
		if (!vp || !start || !end || store.recording) return;
		store.viewMode = 'camera';
		await vp.setPose(cameraPose(start), false);
		await new Promise<void>((r) => requestAnimationFrame(() => requestAnimationFrame(() => r())));
		await vp.setPose(cameraPose(end), true);
	}

	// ── prompt / uploads / gates ────────────────────────────────

	function handleBuild() {
		const text = promptText.trim();
		if (!text) return;
		store.buildFromPrompt(text);
		toast.success(t('stage.builtFromPrompt'));
	}

	function handleAsk() {
		const text = promptText.trim();
		if (!text) return;
		if (onask) onask(text);
		else toast.info(t('stage.askUnavailable'));
	}

	async function onModelFile(e: Event) {
		const input = e.currentTarget as HTMLInputElement;
		const file = input.files?.[0];
		input.value = '';
		if (!file) return;
		const path = await store.uploadFileToAssets(file);
		if (path) {
			store.setEnvironment({ glbPath: path });
			toast.success(t('stage.modelUploaded'));
		}
	}

	async function onBackdropFile(e: Event) {
		const input = e.currentTarget as HTMLInputElement;
		const file = input.files?.[0];
		input.value = '';
		if (!file) return;
		const path = await store.uploadFileToAssets(file);
		if (path) {
			store.setEnvironment({ backdropImagePath: path });
			toast.success(t('stage.backdropUploaded'));
		}
	}

	async function handleApproveGate(gate: 'brief' | 'cut') {
		try {
			await store.recordGate(gate);
			toast.success(t('stage.gateRecorded'));
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('stage.gateRecorded'));
		}
	}

	function openCapture(capture: StageCapture) {
		if (!capture.file_path) return;
		lightbox = {
			src: `/api/file?path=${encodeURIComponent(capture.file_path)}`,
			kind: capture.kind,
			caption: capture.label ?? '',
		};
	}

	async function deleteCapture(capture: StageCapture) {
		await store.deleteCapture(capture.id);
	}

	// ── keyboard shortcuts (W/E/R, undo/redo) ───────────────────

	$effect(() => {
		const onKeyDown = (e: KeyboardEvent) => {
			const target = e.target as HTMLElement | null;
			const isTyping =
				target &&
				(target.tagName === 'INPUT' ||
					target.tagName === 'TEXTAREA' ||
					target.tagName === 'SELECT' ||
					target.isContentEditable);
			if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z') {
				if (isTyping) return;
				e.preventDefault();
				if (e.shiftKey) store.redo();
				else store.undo();
				return;
			}
			if (isTyping) return;
			const lower = e.key.toLowerCase();
			if (lower === 'w') store.transformMode = 'translate';
			else if (lower === 'e') store.transformMode = 'rotate';
			else if (lower === 'r') store.transformMode = 'scale';
		};
		window.addEventListener('keydown', onKeyDown);
		return () => window.removeEventListener('keydown', onKeyDown);
	});
</script>

<div class="otv-d3d-shell" data-testid="director-desk">
	<header class="otv-d3d-header">
		<div class="otv-d3d-header-left">
			{#if backHref}
				<a class="otv-d3d-btn xs" data-testid="d3d-back-canvas" href={backHref}>← {t('stage.backToCanvas')}</a>
			{/if}
			<div class="otv-d3d-title-wrap">
				<span class="otv-d3d-brand-dot">
					<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
						<path d="M2 3h12v4H2zM4 12h8M5 7v5M11 7v5" />
					</svg>
				</span>
				<span class="otv-d3d-title">{t('stage.title')}</span>
				{#if store.title}
					<span class="otv-d3d-pill">{store.title}</span>
				{/if}
			</div>
			<div class="otv-d3d-divider-v"></div>
			<button
				type="button"
				class="otv-d3d-icon-btn"
				aria-expanded={leftOpen}
				aria-label={t('stage.toggleLeft')}
				title={t('stage.toggleLeft')}
				onclick={() => (leftOpen = !leftOpen)}>
				<svg viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true">
					<rect x="1.5" y="2.5" width="13" height="11" rx="1.5" /><path d="M6 2.5v11" />
				</svg>
			</button>
			<button
				type="button"
				class="otv-d3d-icon-btn"
				data-testid="d3d-undo"
				disabled={!store.canUndo}
				title={t('stage.undo')}
				aria-label={t('stage.undo')}
				onclick={() => store.undo()}>↶</button
			>
			<button
				type="button"
				class="otv-d3d-icon-btn"
				data-testid="d3d-redo"
				disabled={!store.canRedo}
				title={t('stage.redo')}
				aria-label={t('stage.redo')}
				onclick={() => store.redo()}>↷</button
			>
			<span class="otv-d3d-muted-note" data-testid="d3d-save-status">
				{store.saving ? t('stage.saving') : store.lastSavedAt ? t('stage.saved') : ''}
			</span>
		</div>

		<div class="otv-d3d-header-center">
			<div class="otv-d3d-segmented" role="tablist" aria-label={t('stage.viewMode')}>
				<button
					type="button"
					class="otv-d3d-seg-btn"
					class:active={store.viewMode === 'director'}
					data-testid="d3d-mode-director"
					onclick={() => (store.viewMode = 'director')}>{t('stage.directorView')}</button
				>
				<button
					type="button"
					class="otv-d3d-seg-btn"
					class:active={store.viewMode === 'camera'}
					data-testid="d3d-mode-camera"
					onclick={() => (store.viewMode = 'camera')}>{t('stage.cameraView')}</button
				>
			</div>
			{#if store.viewMode === 'camera'}
				<select
					class="otv-d3d-select"
					aria-label={t('stage.activeCamera')}
					data-testid="d3d-camera-select"
					value={store.doc.activeCameraId ?? ''}
					onchange={(e) => {
						const id = e.currentTarget.value;
						store.setActiveCamera(id);
						store.select({ kind: 'camera', id });
					}}
				>
					{#each store.doc.cameras as cam (cam.id)}
						<option value={cam.id}>{cam.label}</option>
					{/each}
				</select>
			{/if}
		</div>

		<div class="otv-d3d-header-right">
			<button
				type="button"
				class="otv-d3d-btn"
				data-testid="d3d-sync-cams"
				disabled={busy}
				onclick={() => void handleSyncAllCams()}
			>
				{store.syncing ? t('stage.working') : store.canvasId != null ? t('stage.syncAllCams') : t('stage.captureAllCams')}
			</button>
			<button
				type="button"
				class="otv-d3d-btn"
				data-testid="d3d-record-ab"
				disabled={busy || store.doc.cameras.length < 2}
				onclick={() => void handleRecordAB()}
			>
				{store.recording ? t('stage.recording') : t('stage.recordAB')}
			</button>
			<button
				type="button"
				class="otv-d3d-btn primary"
				data-testid="d3d-capture"
				disabled={busy}
				onclick={() => void captureCamera(store.activeCamera)}
			>
				{store.captureBusy ? t('stage.working') : store.canvasId != null ? t('stage.captureToCanvas') : t('stage.capture')}
			</button>
		</div>
	</header>

	<div class="otv-d3d-body">
		<nav class="otv-d3d-rail" aria-label={t('stage.tools')}>
			{#each RAIL as item (item.id)}
				{@const count = railCount(item.id)}
				<button
					type="button"
					class="otv-d3d-rail-btn"
					class:active={leftOpen && leftTab === item.id}
					title={t(item.key)}
					data-testid={`d3d-rail-${item.id}`}
					onclick={() => selectTab(item.id)}
				>
					<span class="otv-d3d-rail-icon">
						<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" aria-hidden="true">
							<path d={item.glyph} />
						</svg>
					</span>
					<span class="otv-d3d-rail-label">{t(item.key)}{count != null && count > 0 ? ` ${count}` : ''}</span>
				</button>
			{/each}
		</nav>

		{#if leftOpen}
			<aside class="otv-d3d-left-drawer">
				<StageDrawer
					{store}
					tab={leftTab}
					onfocus={(target) => viewport?.focusObject(target)}
					onAddCameraFromView={handleAddCameraFromView}
					onPreviewAB={() => void handlePreviewAB()}
					onRecordAB={() => void handleRecordAB()}
					onRecordMotion={() => void handleRecordMotion()}
					onUploadModel={() => fileModel?.click()}
					onUploadBackdrop={() => fileBackdrop?.click()}
					onOpenCapture={openCapture}
					onDeleteCapture={(capture) => void deleteCapture(capture)}
					onApproveGate={(gate) => void handleApproveGate(gate)}
				/>
			</aside>
		{/if}

		<main class="otv-d3d-center">
			<StageViewport bind:this={viewport} {store} />

			{#if !store.loaded}
				<div class="dd-loading" data-testid="d3d-loading">{t('stage.preparing')}</div>
			{/if}

			<div class="otv-d3d-bottom-dock">
				<div class="otv-d3d-float-pill">
					<button
						type="button"
						class="otv-d3d-tool-pill-btn"
						class:active={store.transformMode === 'translate'}
						title="W"
						data-testid="d3d-tool-move"
						onclick={() => (store.transformMode = 'translate')}>{t('stage.tool.move')}</button
					>
					<button
						type="button"
						class="otv-d3d-tool-pill-btn"
						class:active={store.transformMode === 'rotate'}
						title="E"
						data-testid="d3d-tool-rotate"
						onclick={() => (store.transformMode = 'rotate')}>{t('stage.tool.rotate')}</button
					>
					<button
						type="button"
						class="otv-d3d-tool-pill-btn"
						class:active={store.transformMode === 'scale'}
						title="R"
						data-testid="d3d-tool-scale"
						onclick={() => (store.transformMode = 'scale')}>{t('stage.tool.scale')}</button
					>
					<span class="otv-d3d-divider-v"></span>
					<button
						type="button"
						class="otv-d3d-tool-pill-btn"
						class:active={store.doc.showGrid !== false}
						data-testid="d3d-toggle-grid"
						onclick={() => store.setShowGrid(store.doc.showGrid === false)}>{t('stage.grid')}</button
					>
					<button
						type="button"
						class="otv-d3d-tool-pill-btn"
						class:active={store.doc.showThirds !== false}
						data-testid="d3d-toggle-thirds"
						onclick={() => store.setShowThirds(store.doc.showThirds === false)}>{t('stage.thirds')}</button
					>
				</div>
				<form
					class="otv-d3d-prompt-bar"
					onsubmit={(e) => {
						e.preventDefault();
						handleBuild();
					}}
				>
					<span class="otv-d3d-prompt-icon" aria-hidden="true">✦</span>
					<input
						class="otv-d3d-prompt-input"
						data-testid="d3d-prompt-input"
						placeholder={t('stage.promptPlaceholder')}
						bind:value={promptText}
					/>
					<button type="submit" class="otv-d3d-btn primary xs" data-testid="d3d-build-btn">
						{t('stage.build')}
					</button>
					<button type="button" class="otv-d3d-btn xs" data-testid="d3d-ask-btn" onclick={handleAsk}>
						{t('stage.askAgent')}
					</button>
				</form>
			</div>
		</main>

		<aside class="otv-d3d-inspector">
			<StageInspector {store} onoverwriteCamera={handleOverwriteCamera} />
		</aside>
	</div>

	<input
		class="otv-d3d-hidden-input"
		type="file"
		accept=".glb,.gltf,.obj"
		bind:this={fileModel}
		onchange={onModelFile}
	/>
	<input
		class="otv-d3d-hidden-input"
		type="file"
		accept="image/*"
		bind:this={fileBackdrop}
		onchange={onBackdropFile}
	/>

	{#if lightbox}
		<ImageLightbox
			src={lightbox.src}
			kind={lightbox.kind}
			caption={lightbox.caption}
			onClose={() => (lightbox = null)}
		/>
	{/if}
</div>

<style>
	.dd-loading {
		position: absolute;
		inset: 0;
		display: grid;
		place-items: center;
		background: color-mix(in srgb, var(--otv-bg) 70%, transparent);
		color: var(--otv-text-2);
		font-size: 13px;
		z-index: 4;
	}
</style>

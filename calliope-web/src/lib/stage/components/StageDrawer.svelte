<script lang="ts">
	import { language, t } from '$lib/i18n.svelte';
	import { fileUrlForPath, type StageCapture } from '$lib/stage/api';
	import { POSE_PRESETS } from '$lib/stage/mannequin';
	import {
		focalLengthToFov,
		fovToFocalLength,
		PROP_CATALOG,
		SHOT_PRESETS,
		type DirectorFormationId,
	} from '$lib/stage/sceneBuilder';
	import { cameraFocal, type StageStore } from '$lib/stage/stageStore.svelte';
	import type { Stage3DPropKind } from '$lib/stage/types';

	export type StageTab =
		| 'scene'
		| 'actors'
		| 'cameras'
		| 'props'
		| 'lighting'
		| 'motion'
		| 'snaps';

	interface Props {
		store: StageStore;
		tab: StageTab;
		onfocus: (target: [number, number, number]) => void;
		onAddCameraFromView: () => void;
		onPreviewAB: () => void;
		onRecordAB: () => void;
		onRecordMotion: () => void;
		onUploadModel: () => void;
		onUploadBackdrop: () => void;
		onOpenCapture: (capture: StageCapture) => void;
		onDeleteCapture: (capture: StageCapture) => void;
		onApproveGate: (gate: 'brief' | 'cut') => void;
	}

	let {
		store,
		tab,
		onfocus,
		onAddCameraFromView,
		onPreviewAB,
		onRecordAB,
		onRecordMotion,
		onUploadModel,
		onUploadBackdrop,
		onOpenCapture,
		onDeleteCapture,
		onApproveGate,
	}: Props = $props();

	let search = $state('');
	const isZh = $derived(language.current === 'zh');
	const q = $derived(search.trim().toLowerCase());
	const filteredActors = $derived(
		store.doc.actors.filter((a) => !q || a.label.toLowerCase().includes(q)),
	);
	const filteredProps = $derived(
		(store.doc.props ?? []).filter(
			(p) => !q || p.label.toLowerCase().includes(q) || p.kind.toLowerCase().includes(q),
		),
	);
	const filteredCameras = $derived(
		store.doc.cameras.filter((c) => !q || c.label.toLowerCase().includes(q)),
	);

	const FORMATIONS: Array<{ id: DirectorFormationId; en: string; zh: string }> = [
		{ id: 'dialogue', en: 'OTS Dialogue', zh: '正反打对话' },
		{ id: 'chase', en: 'Chase', zh: '前后追逐' },
		{ id: 'standoff', en: 'Standoff', zh: '双人对峙' },
		{ id: 'trio', en: 'Trio Circle', zh: '三人围合' },
	];

	const LIGHTING: Array<{ id: 'studio' | 'cyber' | 'golden'; en: string; zh: string }> = [
		{ id: 'studio', en: 'Studio', zh: '棚拍' },
		{ id: 'cyber', en: 'Cyber', zh: '赛博' },
		{ id: 'golden', en: 'Golden', zh: '暖阳' },
	];

	function poseLabel(preset: string | undefined): string {
		const spec = POSE_PRESETS[(preset ?? 'idle') as keyof typeof POSE_PRESETS] ?? POSE_PRESETS.idle;
		return isZh ? spec.labelZh : spec.labelEn;
	}

	function propLabel(kind: Stage3DPropKind): string {
		const item = PROP_CATALOG.find((c) => c.kind === kind);
		if (!item) return kind;
		return isZh ? item.labelZh : item.labelEn;
	}

	function focalOf(cam: { focalLengthMm?: number; fov?: number }): number {
		return cam.focalLengthMm ?? fovToFocalLength(cam.fov ?? 45);
	}

	function onSelectActor(id: string, position: [number, number, number]) {
		store.select({ kind: 'actor', id });
		onfocus(position);
	}

	function onSelectProp(id: string, position: [number, number, number]) {
		store.select({ kind: 'prop', id });
		onfocus(position);
	}

	function onSelectCamera(id: string) {
		store.setActiveCamera(id);
		store.select({ kind: 'camera', id });
		store.viewMode = 'camera';
	}

	function applyFocalPreset(preset: (typeof SHOT_PRESETS)[number]) {
		const cam = store.activeCamera;
		if (!cam) return;
		store.updateCamera(cam.id, {
			focalLengthMm: preset.focalLengthMm,
			fov: focalLengthToFov(preset.focalLengthMm),
			shotPreset: preset.id,
		});
		store.viewMode = 'camera';
	}

	const selectedActorTrack = $derived(
		store.selectedActor ? (store.motion.actorTracks[store.selectedActor.id] ?? []) : [],
	);
	const propsList = $derived(store.doc.props ?? []);
	const gateList: Array<'brief' | 'cut'> = ['brief', 'cut'];
</script>

<div class="otv-d3d-panel-scroll" data-testid="stage-drawer" data-tab={tab}>
	{#if tab === 'scene'}
		<div class="otv-d3d-panel-header">
			<span>{t('stage.tab.scene')}</span>
			<span class="otv-d3d-pill">{store.doc.actors.length + (store.doc.props ?? []).length + store.doc.cameras.length}</span>
		</div>
		<div class="otv-d3d-search-box">
			<input
				type="text"
				class="otv-d3d-input-bare"
				placeholder={t('stage.searchPlaceholder')}
				bind:value={search}
			/>
		</div>

		<div class="otv-d3d-tree-group">
			<div class="otv-d3d-tree-group-title">
				<span>{t('stage.actors')} ({filteredActors.length})</span>
				<button type="button" class="otv-d3d-icon-btn xs" onclick={() => store.addActor()} title={t('stage.addActor')}>＋</button>
			</div>
			{#each filteredActors as actor (actor.id)}
				<div class="otv-d3d-tree-row" class:active={store.selected?.kind === 'actor' && store.selected.id === actor.id}>
					<button type="button" class="otv-d3d-tree-select" onclick={() => onSelectActor(actor.id, actor.position)}>
						<svg viewBox="0 0 12 12" class="otv-d3d-dot-svg" aria-hidden="true">
							<circle cx="6" cy="6" r="5" fill={actor.color || '#22d3ee'} />
						</svg>
						<span class="otv-d3d-tree-label">{actor.label}</span>
					</button>
					<button
						type="button"
						class="otv-d3d-icon-btn xs"
						title={t('stage.visibility')}
						onclick={() => store.updateActor(actor.id, { visible: actor.visible === false })}
					>{actor.visible === false ? '◌' : '◉'}</button
					>
					{#if store.doc.actors.length > 1}
						<button
							type="button"
							class="otv-d3d-icon-btn xs"
							title={t('stage.delete')}
							onclick={() => store.removeActor(actor.id)}>✕</button
						>
					{/if}
				</div>
			{/each}
		</div>

		<div class="otv-d3d-tree-group">
			<div class="otv-d3d-tree-group-title">
				<span>{t('stage.props')} ({filteredProps.length})</span>
			</div>
			{#if filteredProps.length === 0}
				<div class="otv-d3d-muted-note">{t('stage.noPropsHint')}</div>
			{:else}
				{#each filteredProps as prop (prop.id)}
					<div class="otv-d3d-tree-row" class:active={store.selected?.kind === 'prop' && store.selected.id === prop.id}>
						<button type="button" class="otv-d3d-tree-select" onclick={() => onSelectProp(prop.id, prop.position)}>
							<span class="otv-d3d-xyz-tag">▣</span>
							<span class="otv-d3d-tree-label">{prop.label}</span>
						</button>
						<button
							type="button"
							class="otv-d3d-icon-btn xs"
							title={t('stage.visibility')}
							onclick={() => store.updateProp(prop.id, { visible: prop.visible === false })}
						>{prop.visible === false ? '◌' : '◉'}</button
						>
						<button
							type="button"
							class="otv-d3d-icon-btn xs"
							title={t('stage.delete')}
							onclick={() => store.removeProp(prop.id)}>✕</button
						>
					</div>
				{/each}
			{/if}
		</div>

		<div class="otv-d3d-tree-group">
			<div class="otv-d3d-tree-group-title">
				<span>{t('stage.cameras')} ({filteredCameras.length})</span>
			</div>
			{#each filteredCameras as cam (cam.id)}
				<div class="otv-d3d-tree-row" class:active={store.selected?.kind === 'camera' && store.selected.id === cam.id}>
					<button type="button" class="otv-d3d-tree-select" onclick={() => onSelectCamera(cam.id)}>
						<span class="otv-d3d-xyz-tag">◉</span>
						<span class="otv-d3d-tree-label">{cam.label}</span>
					</button>
					<span class="otv-d3d-muted-note">{focalOf(cam)}mm</span>
				</div>
			{/each}
		</div>
	{:else if tab === 'actors'}
		<div class="otv-d3d-panel-header">
			<span>{t('stage.actorsTitle')}</span>
			<button type="button" class="otv-d3d-btn primary xs" onclick={() => store.addActor()}>
				{t('stage.addActor')}
			</button>
		</div>
		<div class="otv-d3d-section-label">{t('stage.formations')}</div>
		<div class="otv-d3d-grid-2">
			{#each FORMATIONS as f (f.id)}
				<button type="button" class="otv-d3d-btn xs" onclick={() => store.applyFormation(f.id)}>
					{isZh ? f.zh : f.en}
				</button>
			{/each}
		</div>
		<div class="otv-d3d-section-label">{t('stage.stageActors')}</div>
		<div class="otv-d3d-card-list">
			{#each store.doc.actors as actor (actor.id)}
				<button
					type="button"
					class="otv-d3d-card-btn"
					class:active={store.selected?.kind === 'actor' && store.selected.id === actor.id}
					onclick={() => onSelectActor(actor.id, actor.position)}
				>
					<svg viewBox="0 0 16 16" class="otv-d3d-swatch-svg" aria-hidden="true">
						<circle cx="8" cy="8" r="7" fill={actor.color || '#22d3ee'} />
					</svg>
					<span class="otv-d3d-item-card-meta">
						<span class="otv-d3d-item-card-title">{actor.label}</span>
						<span class="otv-d3d-item-card-sub">
							{poseLabel(actor.posePreset)} · {actor.position[0].toFixed(1)}, {actor.position[2].toFixed(1)}
						</span>
					</span>
				</button>
			{/each}
		</div>
	{:else if tab === 'cameras'}
		<div class="otv-d3d-panel-header">
			<span>{t('stage.camerasTitle')}</span>
			<button type="button" class="otv-d3d-btn primary xs" onclick={onAddCameraFromView}>
				{t('stage.pinView')}
			</button>
		</div>
		<div class="otv-d3d-card-list">
			{#each store.doc.cameras as cam (cam.id)}
				{@const isAct = cam.id === store.activeCamera?.id}
				{@const isStart = cam.id === store.doc.startCameraId}
				{@const isEnd = cam.id === store.doc.endCameraId}
				<button type="button" class="otv-d3d-card-btn" class:active={isAct} onclick={() => onSelectCamera(cam.id)}>
					<span class="otv-d3d-xyz-tag">◉</span>
					<span class="otv-d3d-item-card-meta">
						<span class="otv-d3d-item-card-title">{cam.label}</span>
						<span class="otv-d3d-item-card-sub">{cameraFocal(cam)}mm · {cam.aspectRatio ?? '16:9'}</span>
					</span>
					{#if isStart || isEnd}
						<span class="otv-d3d-pill" class:info={isStart} class:warning={isEnd && !isStart}>
							{isStart && isEnd ? 'A/B' : isStart ? 'A' : 'B'}
						</span>
					{/if}
				</button>
			{/each}
		</div>
		<div class="otv-d3d-section-label">{t('stage.focalPresets')}</div>
		<div class="otv-d3d-grid-2">
			{#each SHOT_PRESETS as preset (preset.id)}
				<button type="button" class="otv-d3d-btn xs" onclick={() => applyFocalPreset(preset)}>
					{isZh ? preset.labelZh : preset.labelEn}
				</button>
			{/each}
		</div>
		<div class="otv-d3d-section-label">{t('stage.abMove')}</div>
		<div class="otv-d3d-ab-row">
			<select
				class="otv-d3d-select"
				aria-label={t('stage.startCameraA')}
				value={store.doc.startCameraId ?? ''}
				onchange={(e) => store.setCameraMove(e.currentTarget.value, undefined)}
			>
				{#each store.doc.cameras as cam (cam.id)}
					<option value={cam.id}>{cam.label}</option>
				{/each}
			</select>
			<span>→</span>
			<select
				class="otv-d3d-select"
				aria-label={t('stage.endCameraB')}
				value={store.doc.endCameraId ?? ''}
				onchange={(e) => store.setCameraMove(undefined, e.currentTarget.value)}
			>
				{#each store.doc.cameras as cam (cam.id)}
					<option value={cam.id}>{cam.label}</option>
				{/each}
			</select>
		</div>
		<div class="otv-d3d-grid-2">
			<button
				type="button"
				class="otv-d3d-btn xs"
				disabled={store.doc.cameras.length < 2 || store.recording}
				onclick={onPreviewAB}>{t('stage.previewAB')}</button
			>
			<button
				type="button"
				class="otv-d3d-btn primary xs"
				disabled={store.doc.cameras.length < 2 || store.recording}
				onclick={onRecordAB}>{store.recording ? t('stage.recording') : t('stage.recordMP4')}</button
			>
		</div>
	{:else if tab === 'props'}
		<div class="otv-d3d-panel-header">
			<span>{t('stage.propsTitle')}</span>
		</div>
		<div class="otv-d3d-section-label">{t('stage.addProcedural')}</div>
		<div class="otv-d3d-grid-2">
			{#each PROP_CATALOG as item (item.kind)}
				<button type="button" class="otv-d3d-btn xs" onclick={() => store.addProp(item.kind)}>
					{isZh ? item.labelZh : item.labelEn}
				</button>
			{/each}
		</div>
		<div class="otv-d3d-section-label">{t('stage.modelSet')}</div>
		<div class="otv-d3d-grid-2">
			<button type="button" class="otv-d3d-btn xs" onclick={onUploadModel}>{t('stage.uploadModel')}</button>
			{#if store.doc.glbPath}
				<button type="button" class="otv-d3d-btn xs" onclick={() => store.setEnvironment({ glbPath: null })}>
					{t('stage.clearModel')}
				</button>
			{/if}
		</div>
		<div class="otv-d3d-section-label">{t('stage.stageProps')} ({(store.doc.props ?? []).length})</div>
		<div class="otv-d3d-card-list">
			{#each propsList as prop (prop.id)}
				<div class="otv-d3d-tree-row" class:active={store.selected?.kind === 'prop' && store.selected.id === prop.id}>
					<button type="button" class="otv-d3d-tree-select" onclick={() => onSelectProp(prop.id, prop.position)}>
						<span class="otv-d3d-xyz-tag">▣</span>
						<span class="otv-d3d-tree-label">{prop.label} · {propLabel(prop.kind)}</span>
					</button>
					<button type="button" class="otv-d3d-icon-btn xs" title={t('stage.duplicate')} onclick={() => store.duplicateProp(prop)}>⧉</button>
					<button type="button" class="otv-d3d-icon-btn xs" title={t('stage.delete')} onclick={() => store.removeProp(prop.id)}>✕</button>
				</div>
			{:else}
				<div class="otv-d3d-muted-note">{t('stage.noPropsHint')}</div>
			{/each}
		</div>
	{:else if tab === 'lighting'}
		<div class="otv-d3d-panel-header">
			<span>{t('stage.lightingTitle')}</span>
		</div>
		<div class="otv-d3d-section-label">{t('stage.lightingMood')}</div>
		<div class="otv-d3d-grid-2">
			{#each LIGHTING as mood (mood.id)}
				<button
					type="button"
					class="otv-d3d-btn xs"
					class:primary={store.doc.lightingPreset === mood.id}
					onclick={() => store.setLighting({ lightingPreset: mood.id })}
				>
					{isZh ? mood.zh : mood.en}
				</button>
			{/each}
		</div>
		<label class="otv-d3d-slider-field">
			<span class="otv-d3d-slider-head">
				<span>{t('stage.keyLightAngle')}</span>
				<span class="otv-d3d-mono">{Math.round(store.doc.keyLightAngle ?? 42)}°</span>
			</span>
			<input
				class="dd-slider"
				type="range"
				min="0"
				max="360"
				step="1"
				value={store.doc.keyLightAngle ?? 42}
				onchange={(e) => store.setLighting({ keyLightAngle: Number(e.currentTarget.value) })}
			/>
		</label>
		<label class="otv-d3d-slider-field">
			<span class="otv-d3d-slider-head">
				<span>{t('stage.ambientIntensity')}</span>
				<span class="otv-d3d-mono">{(store.doc.ambientIntensity ?? 1).toFixed(2)}</span>
			</span>
			<input
				class="dd-slider"
				type="range"
				min="0.2"
				max="2"
				step="0.05"
				value={store.doc.ambientIntensity ?? 1}
				onchange={(e) => store.setLighting({ ambientIntensity: Number(e.currentTarget.value) })}
			/>
		</label>
		<div class="otv-d3d-section-label">{t('stage.environment')}</div>
		<div class="otv-d3d-grid-2">
			<button type="button" class="otv-d3d-btn xs" onclick={onUploadBackdrop}>{t('stage.uploadBackdrop')}</button>
			{#if store.doc.backdropImagePath}
				<button type="button" class="otv-d3d-btn xs" onclick={() => store.setEnvironment({ backdropImagePath: null })}>
					{t('stage.clearBackdrop')}
				</button>
			{/if}
		</div>
		<div class="otv-d3d-muted-note">
			{store.doc.glbPath ? store.doc.glbPath : t('stage.noModelNote')}
		</div>
		<div class="otv-d3d-section-label">{t('stage.gates')}</div>
		{#each gateList as gate}
			{@const entry = store.doc.gates?.[gate]}
			<div class="otv-d3d-tree-row">
				<span class="otv-d3d-tree-label">{gate === 'brief' ? t('stage.gateBrief') : t('stage.gateCut')}</span>
				{#if entry?.approved_at}
					<span class="otv-d3d-pill info">{t('stage.approved')}</span>
				{:else}
					<button type="button" class="otv-d3d-btn xs" onclick={() => onApproveGate(gate)}>{t('stage.approve')}</button>
				{/if}
			</div>
		{/each}
	{:else if tab === 'motion'}
		<div class="otv-d3d-panel-header">
			<span>{t('stage.tab.motion')}</span>
			<span class="otv-d3d-pill">{store.motion.durationSec.toFixed(1)}s</span>
		</div>
		<label class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.durationSec')}</span>
			<input
				class="otv-d3d-input"
				type="number"
				min="1"
				max="60"
				step="0.5"
				value={store.motion.durationSec}
				onchange={(e) => store.setDuration(Number(e.currentTarget.value))}
			/>
		</label>
		<div class="otv-d3d-grid-2">
			<button
				type="button"
				class="otv-d3d-btn xs"
				class:primary={store.playing}
				onclick={() => store.setPlaying(!store.playing)}
			>
				{store.playing ? t('stage.pause') : t('stage.play')}
			</button>
			<button
				type="button"
				class="otv-d3d-btn xs"
				disabled={store.playhead <= 0}
				onclick={() => store.setPlayhead(0)}>{t('stage.rewind')}</button
			>
		</div>
		<label class="otv-d3d-slider-field">
			<span class="otv-d3d-slider-head">
				<span>{t('stage.playhead')}</span>
				<span class="otv-d3d-mono">{store.playhead.toFixed(2)}s</span>
			</span>
			<input
				class="dd-slider"
				type="range"
				min="0"
				max={store.motion.durationSec}
				step="0.01"
				value={store.playhead}
				oninput={(e) => store.setPlayhead(Number(e.currentTarget.value))}
			/>
		</label>
		<div class="otv-d3d-section-label">
			{t('stage.keyframes')}{store.selectedActor ? ` · ${store.selectedActor.label}` : ''}
		</div>
		{#if !store.selectedActor}
			<div class="otv-d3d-muted-note">{t('stage.selectActorForKeys')}</div>
		{:else}
			<button
				type="button"
				class="otv-d3d-btn primary xs"
				onclick={() => store.selectedActor && store.addKeyframe(store.selectedActor.id, store.playhead)}
			>
				{t('stage.addKeyframeAt')} {store.playhead.toFixed(2)}s
			</button>
			<div class="otv-d3d-card-list">
				{#each selectedActorTrack as kf (kf.id)}
					<div class="otv-d3d-tree-row">
						<button
							type="button"
							class="otv-d3d-tree-select"
							onclick={() => store.setPlayhead(kf.time)}
						>
							<span class="otv-d3d-mono">{kf.time.toFixed(2)}s</span>
							<span class="otv-d3d-tree-label">
								{kf.position[0].toFixed(1)}, {kf.position[1].toFixed(1)}, {kf.position[2].toFixed(1)}
							</span>
						</button>
						<button
							type="button"
							class="otv-d3d-icon-btn xs"
							title={t('stage.delete')}
							onclick={() => store.selectedActor && store.removeKeyframe(store.selectedActor.id, kf.id)}
						>✕</button>
					</div>
				{:else}
					<div class="otv-d3d-muted-note">{t('stage.noKeyframes')}</div>
				{/each}
			</div>
		{/if}
		<div class="otv-d3d-grid-2">
			<button type="button" class="otv-d3d-btn xs" onclick={() => store.clearMotion()}>
				{t('stage.clearMotion')}
			</button>
			<button
				type="button"
				class="otv-d3d-btn xs"
				disabled={store.recording || Object.keys(store.motion.actorTracks).length === 0}
				onclick={onRecordMotion}
			>
				{store.recording ? t('stage.recording') : t('stage.recordMotion')}
			</button>
		</div>
		<div class="otv-d3d-muted-note">{t('stage.motionHint')}</div>
	{:else if tab === 'snaps'}
		<div class="otv-d3d-panel-header">
			<span>{t('stage.tab.snaps')}</span>
			<span class="otv-d3d-pill">{store.captures.length}</span>
		</div>
		{#if store.captures.length === 0}
			<div class="otv-d3d-muted-note">{t('stage.noCaptures')}</div>
		{:else}
			<div class="otv-d3d-snap-grid">
				{#each store.captures as capture (capture.id)}
					<div class="otv-d3d-snap-card">
						<button
							type="button"
							class="otv-d3d-snap-thumb-btn"
							onclick={() => onOpenCapture(capture)}
							title={capture.label ?? capture.kind}
						>
							{#if capture.kind === 'image' && capture.file_path}
								<img class="otv-d3d-snap-img" src={fileUrlForPath(capture.file_path)} alt={capture.label ?? 'capture'} />
							{:else}
								<span class="otv-d3d-center otv-d3d-mono">▶ {capture.kind}</span>
							{/if}
						</button>
						<div class="otv-d3d-snap-meta">
							<span class="otv-d3d-snap-label">{capture.label ?? t('stage.capture')}</span>
							<button
								type="button"
								class="otv-d3d-icon-btn xs"
								title={t('stage.delete')}
								onclick={() => onDeleteCapture(capture)}>✕</button
							>
						</div>
					</div>
				{/each}
			</div>
		{/if}
	{/if}
</div>

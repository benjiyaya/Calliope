<script lang="ts">
	import { language, t } from '$lib/i18n.svelte';
	import { POSE_ORDER, POSE_PRESETS } from '$lib/stage/mannequin';
	import { PROP_CATALOG, SHOT_PRESETS, focalLengthToFov } from '$lib/stage/sceneBuilder';
	import { ACTOR_SWATCH_COLORS } from '$lib/stage/stageActors';
	import { cameraFocal, type StageStore } from '$lib/stage/stageStore.svelte';
	import type { Stage3DPoseJoints, Stage3DPosePreset, StageAspectRatio, Stage3DPropKind } from '$lib/stage/types';
	import AxisInputs from './AxisInputs.svelte';

	interface Props {
		store: StageStore;
		onoverwriteCamera: (cameraId: string) => void;
	}

	let { store, onoverwriteCamera }: Props = $props();

	const isZh = $derived(language.current === 'zh');

	const DEG = Math.PI / 180;

	interface JointSlider {
		key: keyof Stage3DPoseJoints;
		en: string;
		zh: string;
		min: number;
		max: number;
	}

	const JOINT_SLIDERS: JointSlider[] = [
		{ key: 'headYaw', en: 'Head turn', zh: '转头', min: -75, max: 75 },
		{ key: 'headPitch', en: 'Head nod', zh: '点头', min: -45, max: 45 },
		{ key: 'torsoLean', en: 'Torso lean', zh: '躯干倾斜', min: -35, max: 65 },
		{ key: 'leftArmRaise', en: 'Left arm', zh: '左臂抬起', min: -60, max: 155 },
		{ key: 'rightArmRaise', en: 'Right arm', zh: '右臂抬起', min: -60, max: 155 },
		{ key: 'leftElbow', en: 'Left elbow', zh: '左肘', min: 0, max: 135 },
		{ key: 'rightElbow', en: 'Right elbow', zh: '右肘', min: 0, max: 135 },
		{ key: 'leftLegSwing', en: 'Left leg', zh: '左腿摆动', min: -70, max: 95 },
		{ key: 'rightLegSwing', en: 'Right leg', zh: '右腿摆动', min: -70, max: 95 },
	];

	const ASPECTS: StageAspectRatio[] = ['16:9', '9:16', '1:1', '2.39:1'];

	function poseLabel(preset: Stage3DPosePreset): string {
		const spec = POSE_PRESETS[preset] ?? POSE_PRESETS.idle;
		return isZh ? spec.labelZh : spec.labelEn;
	}

	function propKinds(): Array<Stage3DPropKind> {
		const kinds: Array<Stage3DPropKind> = PROP_CATALOG.map((c) => c.kind);
		if (store.selectedProp?.kind === 'glb') kinds.push('glb');
		return kinds;
	}

	function propKindLabel(kind: Stage3DPropKind): string {
		const item = PROP_CATALOG.find((c) => c.kind === kind);
		if (!item) return kind === 'glb' ? 'GLB' : kind;
		return isZh ? item.labelZh : item.labelEn;
	}

	function jointValue(actorId: string, key: keyof Stage3DPoseJoints): number {
		const actor = store.doc.actors.find((a) => a.id === actorId);
		return actor?.poseJoints?.[key] ?? 0;
	}

	function setJoint(actorId: string, key: keyof Stage3DPoseJoints, deg: number) {
		const actor = store.doc.actors.find((a) => a.id === actorId);
		if (!actor) return;
		store.setActorJoints(actorId, { ...(actor.poseJoints ?? {}), [key]: deg * DEG });
	}
</script>

<div class="otv-d3d-panel-scroll" data-testid="stage-inspector">
	{#if store.selectedActor}
		{@const actor = store.selectedActor}
		<div class="otv-d3d-panel-header">
			<span>{t('stage.inspector.actor')}</span>
			<span class="otv-d3d-pill">{actor.id}</span>
		</div>
		<label class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.label')}</span>
			<input
				class="otv-d3d-input"
				type="text"
				value={actor.label}
				onchange={(e) => store.updateActor(actor.id, { label: e.currentTarget.value })}
			/>
		</label>
		<div class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.color')}</span>
			<div class="otv-d3d-swatches">
				{#each ACTOR_SWATCH_COLORS as swatch (swatch)}
					<button
						type="button"
						class="otv-d3d-swatch-btn"
						class:active={actor.color === swatch}
						title={swatch}
						aria-label={swatch}
						onclick={() => store.updateActor(actor.id, { color: swatch })}
					>
						<svg viewBox="0 0 16 16" class="otv-d3d-swatch-svg" aria-hidden="true">
							<circle cx="8" cy="8" r="6" fill={swatch} />
						</svg>
					</button>
				{/each}
			</div>
		</div>
		<div class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.position')}</span>
			<AxisInputs value={actor.position} onchange={(v) => store.updateActor(actor.id, { position: v })} />
		</div>
		<label class="otv-d3d-slider-field">
			<span class="otv-d3d-slider-head">
				<span>{t('stage.inspector.rotationY')}</span>
				<span class="otv-d3d-mono">{Math.round((actor.rotationY ?? 0) / DEG)}°</span>
			</span>
			<input
				class="dd-slider"
				type="range"
				min={-Math.PI}
				max={Math.PI}
				step="0.01"
				value={actor.rotationY ?? 0}
				onchange={(e) => store.updateActor(actor.id, { rotationY: Number(e.currentTarget.value) })}
			/>
		</label>
		<label class="otv-d3d-slider-field">
			<span class="otv-d3d-slider-head">
				<span>{t('stage.inspector.height')}</span>
				<span class="otv-d3d-mono">{(actor.height ?? 1.72).toFixed(2)} m</span>
			</span>
			<input
				class="dd-slider"
				type="range"
				min="1.2"
				max="2.1"
				step="0.01"
				value={actor.height ?? 1.72}
				onchange={(e) => store.updateActor(actor.id, { height: Number(e.currentTarget.value) })}
			/>
		</label>
		<div class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.pose')}</span>
			<div class="otv-d3d-grid-2">
				{#each POSE_ORDER as preset (preset)}
					<button
						type="button"
						class="otv-d3d-btn xs"
						class:primary={(actor.posePreset ?? 'idle') === preset}
						onclick={() => store.updateActor(actor.id, { posePreset: preset })}
					>
						{poseLabel(preset)}
					</button>
				{/each}
			</div>
		</div>
		<details class="otv-d3d-field">
			<summary class="otv-d3d-label">{t('stage.inspector.joints')}</summary>
			<div class="otv-d3d-tab-panel">
				{#each JOINT_SLIDERS as joint (joint.key)}
					<label class="otv-d3d-slider-field">
						<span class="otv-d3d-slider-head">
							<span>{isZh ? joint.zh : joint.en}</span>
							<span class="otv-d3d-mono">{Math.round(jointValue(actor.id, joint.key) / DEG)}°</span>
						</span>
						<input
							class="dd-slider"
							type="range"
							min={joint.min}
							max={joint.max}
							step="1"
							value={Math.round(jointValue(actor.id, joint.key) / DEG)}
							onchange={(e) => setJoint(actor.id, joint.key, Number(e.currentTarget.value))}
						/>
					</label>
				{/each}
				<button type="button" class="otv-d3d-btn xs" onclick={() => store.setActorJoints(actor.id, {})}>
					{t('stage.inspector.resetJoints')}
				</button>
			</div>
		</details>
		<div class="otv-d3d-grid-2">
			<button
				type="button"
				class="otv-d3d-btn xs"
				disabled={store.doc.actors.length <= 1}
				onclick={() => store.removeActor(actor.id)}>{t('stage.delete')}</button
			>
		</div>
	{:else if store.selectedProp}
		{@const prop = store.selectedProp}
		<div class="otv-d3d-panel-header">
			<span>{t('stage.inspector.prop')}</span>
			<span class="otv-d3d-pill">{prop.id}</span>
		</div>
		<label class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.label')}</span>
			<input
				class="otv-d3d-input"
				type="text"
				value={prop.label}
				onchange={(e) => store.updateProp(prop.id, { label: e.currentTarget.value })}
			/>
		</label>
		<label class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.kind')}</span>
			<select
				class="otv-d3d-select"
				style="max-width:none;width:100%"
				value={prop.kind}
				onchange={(e) => store.updateProp(prop.id, { kind: e.currentTarget.value as Stage3DPropKind })}
			>
				{#each propKinds() as kind (kind)}
					<option value={kind}>{propKindLabel(kind)}</option>
				{/each}
			</select>
		</label>
		<div class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.position')}</span>
			<AxisInputs value={prop.position} onchange={(v) => store.updateProp(prop.id, { position: v })} />
		</div>
		<div class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.rotationDeg')}</span>
			<AxisInputs
				value={[prop.rotation[0] / DEG, prop.rotation[1] / DEG, prop.rotation[2] / DEG]}
				step={1}
				onchange={(v) => store.updateProp(prop.id, { rotation: [v[0] * DEG, v[1] * DEG, v[2] * DEG] })}
			/>
		</div>
		<div class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.scale')}</span>
			<AxisInputs value={prop.scale} onchange={(v) => store.updateProp(prop.id, { scale: v })} />
		</div>
		<label class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.color')}</span>
			<input
				type="color"
				value={prop.color || '#64748b'}
				onchange={(e) => store.updateProp(prop.id, { color: e.currentTarget.value })}
			/>
		</label>
		{#if prop.glbPath}
			<div class="otv-d3d-muted-note">{prop.glbPath}</div>
		{/if}
		<div class="otv-d3d-grid-2">
			<button type="button" class="otv-d3d-btn xs" onclick={() => store.duplicateProp(prop)}>
				{t('stage.duplicate')}
			</button>
			<button type="button" class="otv-d3d-btn xs" onclick={() => store.removeProp(prop.id)}>
				{t('stage.delete')}
			</button>
		</div>
	{:else if store.selectedCamera}
		{@const cam = store.selectedCamera}
		{@const focal = cameraFocal(cam)}
		<div class="otv-d3d-panel-header">
			<span>{t('stage.inspector.camera')}</span>
			<span class="otv-d3d-pill">{cam.id}</span>
		</div>
		<label class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.label')}</span>
			<input
				class="otv-d3d-input"
				type="text"
				value={cam.label}
				onchange={(e) => store.updateCamera(cam.id, { label: e.currentTarget.value })}
			/>
		</label>
		<div class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.position')}</span>
			<AxisInputs value={cam.position} onchange={(v) => store.updateCamera(cam.id, { position: v })} />
		</div>
		<div class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.target')}</span>
			<AxisInputs value={cam.target} onchange={(v) => store.updateCamera(cam.id, { target: v })} />
		</div>
		<label class="otv-d3d-slider-field">
			<span class="otv-d3d-slider-head">
				<span>{t('stage.inspector.focal')}</span>
				<span class="otv-d3d-mono">{Math.round(focal)}mm · {focalLengthToFov(focal)}°</span>
			</span>
			<input
				class="dd-slider"
				type="range"
				min="14"
				max="200"
				step="1"
				value={Math.round(focal)}
				onchange={(e) => store.updateCamera(cam.id, { focalLengthMm: Number(e.currentTarget.value) })}
			/>
		</label>
		<label class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.aspect')}</span>
			<select
				class="otv-d3d-select"
				style="max-width:none;width:100%"
				value={cam.aspectRatio ?? '16:9'}
				onchange={(e) => store.updateCamera(cam.id, { aspectRatio: e.currentTarget.value as StageAspectRatio })}
			>
				{#each ASPECTS as aspect (aspect)}
					<option value={aspect}>{aspect}</option>
				{/each}
			</select>
		</label>
		<label class="otv-d3d-field">
			<span class="otv-d3d-label">{t('stage.inspector.shotPreset')}</span>
			<select
				class="otv-d3d-select"
				style="max-width:none;width:100%"
				value={cam.shotPreset ?? ''}
				onchange={(e) => store.updateCamera(cam.id, { shotPreset: e.currentTarget.value || undefined })}
			>
				<option value="">{t('stage.inspector.freeLens')}</option>
				{#each SHOT_PRESETS as preset (preset.id)}
					<option value={preset.id}>{isZh ? preset.labelZh : preset.labelEn}</option>
				{/each}
			</select>
		</label>
		<div class="otv-d3d-grid-2">
			<button type="button" class="otv-d3d-btn xs" onclick={() => onoverwriteCamera(cam.id)}>
				{t('stage.inspector.overwriteWithView')}
			</button>
			<button
				type="button"
				class="otv-d3d-btn xs"
				class:primary={store.doc.activeCameraId === cam.id}
				onclick={() => {
					store.setActiveCamera(cam.id);
					store.viewMode = 'camera';
				}}
			>
				{t('stage.inspector.setActive')}
			</button>
			<button type="button" class="otv-d3d-btn xs" onclick={() => store.setCameraMove(cam.id, undefined)}>
				{t('stage.inspector.setA')}
			</button>
			<button type="button" class="otv-d3d-btn xs" onclick={() => store.setCameraMove(undefined, cam.id)}>
				{t('stage.inspector.setB')}
			</button>
		</div>
		{#if cam.lastCaptureUrl}
			<img class="otv-d3d-snap-img" src={cam.lastCaptureUrl} alt={cam.label} />
		{/if}
		<div class="otv-d3d-grid-2">
			<button
				type="button"
				class="otv-d3d-btn xs"
				disabled={store.doc.cameras.length <= 1}
				onclick={() => store.removeCamera(cam.id)}>{t('stage.delete')}</button
			>
		</div>
	{:else}
		<div class="otv-d3d-empty-inspector">
			<div class="otv-d3d-empty-title">{t('stage.inspector.emptyTitle')}</div>
			<div class="otv-d3d-muted-note">{t('stage.inspector.emptyHint')}</div>
		</div>
	{/if}
</div>

<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import { t } from '$lib/i18n.svelte';
	import { fileUrlForPath } from '$lib/stage/api';
	import { focalLengthToFov } from '$lib/stage/sceneBuilder';
	import { sampleActorTrack, sampleCameraTrack } from '$lib/stage/sampleStageTrack';
	import { StageEngine, computeCameraGateSize, type Stage3DCameraPose } from '$lib/stage/stageEngine';
	import { cameraFocal, type StageStore } from '$lib/stage/stageStore.svelte';
	import type { StageAspectRatio, Stage3DActor } from '$lib/stage/types';

	interface Props {
		store: StageStore;
	}

	let { store }: Props = $props();

	let host: HTMLDivElement;
	let webglError = $state(false);
	let engineReady = $state(false);
	let engine: StageEngine | null = null;
	let rafId = 0;
	let previewing = false;
	let viewWidth = $state(960);
	let viewHeight = $state(600);

	onMount(() => {
		engine = new StageEngine(host, {
			onSelect: (sel) => store.select(sel),
			onGestureStart: () => store.beginGesture(),
			onGestureEnd: () => store.endGesture(),
			onActorTransform: (id, patch) => store.liveActorTransform(id, patch),
			onPropTransform: (id, patch) => store.livePropTransform(id, patch),
			onCameraPose: (id, pose) => store.liveCameraPose(id, pose),
		});
		if (engine.webglError) {
			webglError = true;
			return;
		}
		engineReady = true;
		return () => {
			stopPlayback();
			engine?.destroy();
			engine = null;
			engineReady = false;
		};
	});

	// ── store → engine sync ────────────────────────────────────────

	$effect(() => {
		if (!engineReady || !engine) return;
		const doc = store.doc;
		engine.setLighting({
			lightingPreset: doc.lightingPreset ?? 'studio',
			keyLightAngle: doc.keyLightAngle ?? 42,
			ambientIntensity: doc.ambientIntensity ?? 1,
			showGrid: doc.showGrid !== false,
		});
	});

	$effect(() => {
		if (!engineReady || !engine) return;
		engine.setBackdrop(fileUrlForPath(store.doc.backdropImagePath));
	});

	$effect(() => {
		if (!engineReady || !engine) return;
		engine.setGlb(fileUrlForPath(store.doc.glbPath));
	});

	$effect(() => {
		if (!engineReady || !engine) return;
		if (store.playing) return; // playback loop drives the rigs
		engine.syncActors(store.doc.actors, store.selected, store.viewMode);
	});

	$effect(() => {
		if (!engineReady || !engine) return;
		engine.syncProps(store.doc.props ?? [], store.selected);
	});

	const activeCamSig = $derived.by(() => {
		const cam = store.activeCamera;
		return cam
			? `${cam.id}|${cam.position.join(',')}|${cam.target.join(',')}|${cam.focalLengthMm ?? ''}|${cam.fov ?? ''}`
			: '';
	});

	$effect(() => {
		if (!engineReady || !engine) return;
		void activeCamSig;
		engine.setViewMode(store.viewMode, store.activeCamera);
	});

	$effect(() => {
		if (!engineReady || !engine) return;
		engine.syncCameras(store.doc.cameras, store.doc.activeCameraId, store.selected, store.viewMode);
	});

	$effect(() => {
		if (!engineReady || !engine) return;
		engine.setTransformMode(store.transformMode);
	});

	$effect(() => {
		if (!engineReady || !engine) return;
		engine.setSelection(store.selected);
	});

	// ── motion playback ────────────────────────────────────────────

	function sampledActorsAt(time: number): Stage3DActor[] {
		const tracks = store.motion.actorTracks;
		return store.doc.actors.map((actor) => {
			const sampled = sampleActorTrack(tracks[actor.id], time);
			if (!sampled) return actor;
			return {
				...actor,
				position: [sampled.position[0], sampled.position[1], sampled.position[2]] as [
					number,
					number,
					number,
				],
				rotationY: sampled.rotationY,
				rotation: [0, sampled.rotationY, 0] as [number, number, number],
				uniformScale: sampled.uniformScale,
				poseJoints: sampled.joints,
			};
		});
	}

	function sampledCameraAt(time: number): Stage3DCameraPose | null {
		const sampled = sampleCameraTrack(store.motion.cameraTrack, time);
		if (!sampled) return null;
		return {
			position: sampled.position,
			target: sampled.target,
			fov: sampled.fov ?? focalLengthToFov(sampled.focalLengthMm ?? 35),
		};
	}

	function startPlayback() {
		if (!engine) return;
		previewing = true;
		const duration = Math.max(0.1, store.motion.durationSec);
		let startTime = store.playhead;
		if (startTime >= duration - 0.01) startTime = 0;
		const startedAt = performance.now() - startTime * 1000;
		const step = () => {
			if (!engine || !store.playing) return;
			const elapsed = (performance.now() - startedAt) / 1000;
			const time = Math.min(duration, elapsed);
			store.setPlayhead(time);
			engine.applySampledActors(sampledActorsAt(time));
			const cam = store.viewMode === 'camera' ? sampledCameraAt(time) : null;
			if (cam) engine.applyMotionCamera(cam);
			else engine.invalidate();
			if (elapsed >= duration) {
				store.setPlaying(false);
				return;
			}
			rafId = requestAnimationFrame(step);
		};
		rafId = requestAnimationFrame(step);
	}

	function stopPlayback() {
		if (rafId) {
			cancelAnimationFrame(rafId);
			rafId = 0;
		}
		if (!previewing) return;
		previewing = false;
		if (!engine) return;
		engine.syncActors(store.doc.actors, store.selected, store.viewMode);
		if (store.viewMode === 'camera') {
			const cam = store.activeCamera;
			if (cam) engine.focusCamera(cam, false);
		}
		engine.invalidate();
	}

	$effect(() => {
		if (!engineReady || !engine) return;
		if (store.playing) untrack(() => startPlayback());
		else untrack(() => stopPlayback());
		return () => untrack(() => stopPlayback());
	});

	const gateSize = $derived(
		computeCameraGateSize(
			Math.max(viewWidth, 1),
			Math.max(viewHeight, 1),
			store.activeCamera?.aspectRatio ?? '16:9',
		),
	);
	const activeFocalMm = $derived(cameraFocal(store.activeCamera));

	// ── imperative API (exported to the desk shell) ────────────────

	export function getPose(): { position: [number, number, number]; target: [number, number, number]; fov: number } {
		return (
			engine?.getPose() ?? {
				position: [-3.8, 3.2, 6.2],
				target: [0, 0.9, 0],
				fov: 45,
			}
		);
	}

	export function captureView(options?: {
		pose?: Stage3DCameraPose;
		aspectRatio?: StageAspectRatio;
		hideHelpers?: boolean;
	}): Promise<Blob | null> {
		return engine?.captureView(options) ?? Promise.resolve(null);
	}

	export function recordCameraMove(
		from: Stage3DCameraPose,
		to: Stage3DCameraPose,
		aspectRatio: StageAspectRatio,
		durationMs?: number,
	): Promise<{ blob: Blob; mimeType: string } | null> {
		return engine?.recordCameraMove(from, to, aspectRatio, durationMs) ?? Promise.resolve(null);
	}

	export function recordMotion(
		durationSec: number,
		aspectRatio: StageAspectRatio,
		sample: (time: number) => { actors: Stage3DActor[]; camera: Stage3DCameraPose | null },
	): Promise<{ blob: Blob; mimeType: string } | null> {
		return engine?.recordMotion(durationSec, aspectRatio, sample) ?? Promise.resolve(null);
	}

	export function setPose(pose: Stage3DCameraPose, animate = true): Promise<void> {
		return engine?.setPose(pose, animate, 320) ?? Promise.resolve();
	}

	export function resetView(): void {
		engine?.resetView();
	}

	export function snapDirectorAxis(axis: 'x' | '-x' | 'y' | 'z' | '-z' | 'reset'): void {
		engine?.snapDirectorAxis(axis);
	}

	export function focusObject(target: [number, number, number]): void {
		engine?.focusObject(target);
	}

	export function focusActiveCamera(): void {
		const cam = store.activeCamera;
		if (cam) engine?.focusCamera(cam, true);
	}

	/** Scrub preview: apply sampled tracks at `time`, or restore live state with null. */
	export function previewAt(time: number | null): void {
		if (!engine) return;
		if (time == null) {
			engine.syncActors(store.doc.actors, store.selected, store.viewMode);
			if (store.viewMode === 'camera') {
				const cam = store.activeCamera;
				if (cam) engine.focusCamera(cam, false);
			}
			engine.invalidate();
			return;
		}
		engine.applySampledActors(sampledActorsAt(time));
		if (store.viewMode === 'camera') {
			const cam = sampledCameraAt(time);
			if (cam) engine.applyMotionCamera(cam);
		}
		engine.invalidate();
	}

	export function sampleActorsAt(time: number): Stage3DActor[] {
		return sampledActorsAt(time);
	}

	export function sampleCameraAt(time: number): Stage3DCameraPose | null {
		return sampledCameraAt(time);
	}
</script>

<div class="otv-d3d-viewport" data-testid="d3d-viewport">
	<div
		class="otv-d3d-canvas-host"
		bind:this={host}
		bind:clientWidth={viewWidth}
		bind:clientHeight={viewHeight}
	></div>

	{#if webglError}
		<div class="otv-d3d-webgl-error">{t('stage.webglError')}</div>
	{/if}

	{#if store.viewMode === 'director'}
		<div class="otv-d3d-axis-gizmo" data-testid="d3d-axis-gizmo">
			<div class="otv-d3d-axis-row">
				<button
					type="button"
					class="otv-d3d-axis-btn otv-d3d-axis-x"
					onclick={() => snapDirectorAxis('x')}
					title={t('stage.snapXPlus')}>+X</button
				>
				<button
					type="button"
					class="otv-d3d-axis-btn otv-d3d-axis-y"
					onclick={() => snapDirectorAxis('y')}
					title={t('stage.snapTop')}>+Y</button
				>
				<button
					type="button"
					class="otv-d3d-axis-btn otv-d3d-axis-z"
					onclick={() => snapDirectorAxis('z')}
					title={t('stage.snapZPlus')}>+Z</button
				>
			</div>
			<div class="otv-d3d-axis-row">
				<button
					type="button"
					class="otv-d3d-axis-btn"
					onclick={() => snapDirectorAxis('-x')}
					title={t('stage.snapXMinus')}>-X</button
				>
				<button
					type="button"
					class="otv-d3d-axis-btn"
					onclick={() => snapDirectorAxis('-z')}
					title={t('stage.snapZMinus')}>-Z</button
				>
				<button
					type="button"
					class="otv-d3d-axis-btn"
					onclick={() => snapDirectorAxis('reset')}
					title={t('stage.resetDirectorView')}>{t('stage.reset')}</button
				>
			</div>
		</div>
	{:else}
		<div class="otv-d3d-viewfinder-layer" aria-hidden="true">
			<div
				class="otv-d3d-cinema-gate"
				style={`width:${gateSize.width}px;height:${gateSize.height}px`}
			>
				{#if store.doc.showThirds !== false}
					<div class="otv-d3d-thirds-grid">
						<span class="otv-d3d-thirds-v1"></span>
						<span class="otv-d3d-thirds-v2"></span>
						<span class="otv-d3d-thirds-h1"></span>
						<span class="otv-d3d-thirds-h2"></span>
					</div>
				{/if}
				<div class="otv-d3d-viewfinder-hud">
					<span class="otv-d3d-rec-dot"></span>
					<span>{store.activeCamera?.label ?? 'Cam 1'}</span>
					<span class="otv-d3d-hud-sep">·</span>
					<span>{activeFocalMm}mm</span>
					<span class="otv-d3d-hud-sep">·</span>
					<span>{store.activeCamera?.aspectRatio ?? '16:9'}</span>
				</div>
				<div class="otv-d3d-viewfinder-hint">{t('stage.viewfinderHint')}</div>
			</div>
		</div>
	{/if}
</div>

<style>
	/* The shell CSS (director-desk.css, ported from opentv) styles these classes.
	   Keep this host fill so the viewport resizes with its column. */
	.otv-d3d-viewport,
	.otv-d3d-canvas-host {
		width: 100%;
		height: 100%;
	}
	.otv-d3d-canvas-host {
		position: absolute;
		inset: 0;
	}
</style>

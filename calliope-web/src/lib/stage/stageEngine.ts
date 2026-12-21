/**
 * Three.js engine for the Director Desk viewport.
 *
 * Ported from nexu-io/opentv `web/src/components/workbenches/director3d/Director3DViewport.tsx`
 * (Apache-2.0): WebGL renderer (ACES, soft shadows), hemisphere + key/fill/rim
 * lighting, the lighting moods, the Orbit + TransformControls rig, click raycast
 * selection, the camera-marker set, the `setViewOffset` aspect gate, capture
 * (≤1440 px) and the A→B MediaRecorder camera move.
 *
 * Calliope changes (marked "Calliope:"):
 * - a plain class driven by Svelte (no React effects);
 * - asset paths are ABSOLUTE and served via `/api/file`;
 * - `recordMotion` renders Calliope's keyframe timeline (actor tracks + camera
 *   track) through the same gate-based MediaRecorder pass;
 * - callbacks split gesture start/end from live transforms so the store can
 *   bracket one undo entry per drag.
 */
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { TransformControls } from 'three/examples/jsm/controls/TransformControls.js';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { OBJLoader } from 'three/examples/jsm/loaders/OBJLoader.js';
import { fileUrlForPath } from './api';
import {
	applyActorPose,
	createArticulatedMannequin,
	updateMannequinTransform,
	type MannequinRig,
} from './mannequin';
import {
	ASPECT_RATIO_OPTIONS,
	createCameraMarkerMesh,
	createProceduralPropMesh,
	focalLengthToFov,
	type DirectorAspectRatio,
	type DirectorLightingPreset,
} from './sceneBuilder';
import type { Stage3DActor, Stage3DCameraPin, Stage3DProp } from './types';
import { disposeObject3D, viewportFrames } from './viewport3d';

export type StageEngineViewMode = 'director' | 'camera';
export type StageEngineTransformMode = 'translate' | 'rotate' | 'scale';
export type StageEngineSelection =
	| { kind: 'actor'; id: string }
	| { kind: 'prop'; id: string }
	| { kind: 'camera'; id: string }
	| null;

export interface Stage3DCameraPose {
	position: [number, number, number];
	target: [number, number, number];
	fov?: number;
}

export interface StageEngineCallbacks {
	onSelect: (selection: StageEngineSelection) => void;
	onGestureStart: () => void;
	onGestureEnd: () => void;
	onActorTransform: (
		actorId: string,
		patch: { position: [number, number, number]; rotation: [number, number, number]; rotationY: number; scale: [number, number, number] },
	) => void;
	onPropTransform: (
		propId: string,
		patch: { position: [number, number, number]; rotation: [number, number, number]; scale: [number, number, number] },
	) => void;
	onCameraPose: (
		cameraId: string,
		pose: { position?: [number, number, number]; target?: [number, number, number] },
	) => void;
	onLoadStats?: (stats: { meshes: number; triangles: number }) => void;
}

interface LightingConfig {
	background: number;
	hemiSky: number;
	hemiGround: number;
	hemiIntensity: number;
	keyColor: number;
	keyIntensity: number;
	fillColor: number;
	fillIntensity: number;
	rimColor: number;
	rimIntensity: number;
	gridCenter: number;
	gridLines: number;
	exposure: number;
}

export const LIGHTING_CONFIGS: Record<DirectorLightingPreset, LightingConfig> = {
	studio: {
		background: 0x13151e,
		hemiSky: 0xeaf0ff,
		hemiGround: 0x262936,
		hemiIntensity: 0.95,
		keyColor: 0xfff8ef,
		keyIntensity: 2.2,
		fillColor: 0xb8d4ff,
		fillIntensity: 0.9,
		rimColor: 0xd8c8ff,
		rimIntensity: 1.0,
		gridCenter: 0x3b4058,
		gridLines: 0x222534,
		exposure: 1.08,
	},
	cyber: {
		background: 0x090b16,
		hemiSky: 0x4fd1ff,
		hemiGround: 0x1e0e2b,
		hemiIntensity: 0.72,
		keyColor: 0x22d3ee,
		keyIntensity: 2.5,
		fillColor: 0xf43f8e,
		fillIntensity: 1.75,
		rimColor: 0x8b5cf6,
		rimIntensity: 1.65,
		gridCenter: 0x1f5f78,
		gridLines: 0x151b2e,
		exposure: 1.15,
	},
	golden: {
		background: 0x181310,
		hemiSky: 0xffe0b2,
		hemiGround: 0x2d221c,
		hemiIntensity: 0.85,
		keyColor: 0xffb347,
		keyIntensity: 2.55,
		fillColor: 0x7cb0e8,
		fillIntensity: 0.85,
		rimColor: 0xff7043,
		rimIntensity: 1.4,
		gridCenter: 0x524234,
		gridLines: 0x2a231e,
		exposure: 1.12,
	},
};

export const DEFAULT_DIRECTOR_POSE: Stage3DCameraPose = {
	position: [-3.8, 3.2, 6.2],
	target: [0, 0.9, 0],
	fov: 45,
};

function round3(n: number): number {
	return Math.round(n * 1000) / 1000;
}

function normalizeLoadedModel(root: THREE.Group, targetMaxSpan = 1.8): THREE.Group {
	root.updateMatrixWorld(true);
	const box = new THREE.Box3().setFromObject(root);
	if (!box.isEmpty()) {
		const size = new THREE.Vector3();
		const center = new THREE.Vector3();
		box.getSize(size);
		box.getCenter(center);
		const maxDim = Math.max(size.x, size.y, size.z, 0.01);
		const scaleFactor = maxDim > 6 || maxDim < 0.25 ? targetMaxSpan / maxDim : 1;
		root.scale.multiplyScalar(scaleFactor);
		root.updateMatrixWorld(true);
		const scaledBox = new THREE.Box3().setFromObject(root);
		const scaledCenter = new THREE.Vector3();
		scaledBox.getCenter(scaledCenter);
		root.position.set(-scaledCenter.x, -scaledBox.min.y, -scaledCenter.z);
	}
	root.traverse((child) => {
		const mesh = child as THREE.Mesh;
		if (mesh.isMesh) {
			mesh.castShadow = true;
			mesh.receiveShadow = true;
			if (!mesh.material) {
				mesh.material = new THREE.MeshStandardMaterial({
					color: 0x94a3b8,
					roughness: 0.6,
					metalness: 0.15,
				});
			}
		}
	});
	return root;
}

/** The camera gate rectangle inside the viewport (CSS px) for an aspect ratio. */
export function computeCameraGateSize(
	containerW: number,
	containerH: number,
	aspect: DirectorAspectRatio,
): { width: number; height: number } {
	const ratioSpec =
		ASPECT_RATIO_OPTIONS.find((opt) => opt.value === aspect) ?? ASPECT_RATIO_OPTIONS[0];
	const targetRatio = ratioSpec.ratio;
	const padW = Math.max(containerW - 32, 160);
	const padH = Math.max(containerH - 32, 120);
	const containerRatio = padW / padH;
	if (containerRatio > targetRatio) {
		return { width: Math.round(padH * targetRatio), height: Math.round(padH) };
	}
	return { width: Math.round(padW), height: Math.round(padW / targetRatio) };
}

function preferredRecordingMime(): string {
	const preferredTypes = [
		'video/mp4;codecs=avc1',
		'video/webm;codecs=vp9',
		'video/webm;codecs=vp8',
		'video/webm',
	];
	return (
		preferredTypes.find((type) => {
			try {
				return MediaRecorder.isTypeSupported(type);
			} catch {
				return false;
			}
		}) ?? ''
	);
}

export class StageEngine {
	webglError = false;
	scene: THREE.Scene | null = null;

	private container: HTMLElement;
	private callbacks: StageEngineCallbacks;
	private renderer!: THREE.WebGLRenderer;
	private camera!: THREE.PerspectiveCamera;
	private gateCamera!: THREE.PerspectiveCamera;
	private orbit!: OrbitControls;
	private transform!: TransformControls;
	private hemi!: THREE.HemisphereLight;
	private keyLight!: THREE.DirectionalLight;
	private fillLight!: THREE.DirectionalLight;
	private rimLight!: THREE.DirectionalLight;
	private shadowFloor!: THREE.Mesh;
	private grid: THREE.GridHelper | null = null;
	private glbGroup = new THREE.Group();
	private propsGroup = new THREE.Group();
	private actorsGroup = new THREE.Group();
	private camerasGroup = new THREE.Group();
	private actorRigs = new Map<string, MannequinRig>();
	private propObjects = new Map<string, { sig: string; obj: THREE.Group }>();
	private backdropTexture: THREE.Texture | null = null;
	private frames: { invalidate: () => void; dispose: () => void } | null = null;

	private viewMode: StageEngineViewMode = 'director';
	private prevViewMode: StageEngineViewMode = 'director';
	private selection: StageEngineSelection = null;
	private activeCameraId: string | undefined;
	private transformMode: StageEngineTransformMode = 'translate';
	private lightingPreset: DirectorLightingPreset = 'studio';
	private showGrid = true;
	private isTcDragging = false;
	private orbitGesture = false;
	private directorPose: Stage3DCameraPose = { ...DEFAULT_DIRECTOR_POSE };

	// Animated camera move state
	private animStartPos: THREE.Vector3 | null = null;
	private animStartLook: THREE.Vector3 | null = null;
	private animTargetPos: THREE.Vector3 | null = null;
	private animTargetLook: THREE.Vector3 | null = null;
	private animStartFov = 45;
	private animTargetFov = 45;
	private animStartTime = 0;
	private animDurationMs = 360;
	private animResolve: (() => void) | null = null;

	// Recording state (A→B move or keyframe motion)
	private recording: {
		aspectRatio: DirectorAspectRatio;
		drawFrame: (width: number, height: number) => void;
	} | null = null;

	private isDestroyed = false;
	private resizeObserver: ResizeObserver | null = null;

	constructor(container: HTMLElement, callbacks: StageEngineCallbacks) {
		this.container = container;
		this.callbacks = callbacks;
		try {
			this.renderer = new THREE.WebGLRenderer({
				antialias: true,
				preserveDrawingBuffer: true,
				alpha: false,
				powerPreference: 'high-performance',
			});
		} catch {
			this.webglError = true;
			return;
		}
		const initW = Math.max(container.clientWidth, 320);
		const initH = Math.max(container.clientHeight, 240);
		this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
		this.renderer.setSize(initW, initH, false);
		this.renderer.outputColorSpace = THREE.SRGBColorSpace;
		this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
		this.renderer.toneMappingExposure = LIGHTING_CONFIGS[this.lightingPreset].exposure;
		this.renderer.shadowMap.enabled = true;
		this.renderer.shadowMap.type = THREE.PCFShadowMap; // r187 removed PCFSoft (it aliases to PCF, with a warning)
		this.renderer.domElement.style.width = '100%';
		this.renderer.domElement.style.height = '100%';
		this.renderer.domElement.style.display = 'block';
		container.appendChild(this.renderer.domElement);

		const scene = new THREE.Scene();
		scene.background = new THREE.Color(LIGHTING_CONFIGS[this.lightingPreset].background);
		this.scene = scene;

		const camera = new THREE.PerspectiveCamera(45, initW / initH, 0.05, 400);
		camera.position.set(...DEFAULT_DIRECTOR_POSE.position);
		this.camera = camera;

		const orbit = new OrbitControls(camera, this.renderer.domElement);
		orbit.enableDamping = true;
		orbit.dampingFactor = 0.08;
		orbit.rotateSpeed = 0.85;
		orbit.zoomSpeed = 0.95;
		orbit.panSpeed = 0.8;
		orbit.maxDistance = 100;
		orbit.minDistance = 0.35;
		orbit.target.set(...DEFAULT_DIRECTOR_POSE.target);
		orbit.update();
		this.orbit = orbit;

		const transform = new TransformControls(camera, this.renderer.domElement);
		transform.setMode(this.transformMode);
		transform.setSize(0.85);
		const tcHelper = transform.getHelper();
		tcHelper.visible = false;
		scene.add(tcHelper);
		this.transform = transform;

		const cfg = LIGHTING_CONFIGS[this.lightingPreset];
		const hemi = new THREE.HemisphereLight(cfg.hemiSky, cfg.hemiGround, cfg.hemiIntensity);
		scene.add(hemi);
		this.hemi = hemi;

		const keyLight = new THREE.DirectionalLight(cfg.keyColor, cfg.keyIntensity);
		keyLight.castShadow = true;
		keyLight.shadow.mapSize.set(2048, 2048);
		keyLight.shadow.camera.near = 0.5;
		keyLight.shadow.camera.far = 36;
		keyLight.shadow.camera.left = -8;
		keyLight.shadow.camera.right = 8;
		keyLight.shadow.camera.top = 8;
		keyLight.shadow.camera.bottom = -8;
		keyLight.shadow.bias = -0.0005;
		scene.add(keyLight);
		this.keyLight = keyLight;

		const fillLight = new THREE.DirectionalLight(cfg.fillColor, cfg.fillIntensity);
		fillLight.position.set(-7, 5, 4);
		scene.add(fillLight);
		this.fillLight = fillLight;

		const rimLight = new THREE.DirectionalLight(cfg.rimColor, cfg.rimIntensity);
		rimLight.position.set(-3, 6, -8);
		scene.add(rimLight);
		this.rimLight = rimLight;

		const shadowFloor = new THREE.Mesh(
			new THREE.PlaneGeometry(40, 40),
			new THREE.ShadowMaterial({ opacity: 0.32 }),
		);
		shadowFloor.rotation.x = -Math.PI / 2;
		shadowFloor.position.y = -0.001;
		shadowFloor.receiveShadow = true;
		scene.add(shadowFloor);
		this.shadowFloor = shadowFloor;

		scene.add(this.glbGroup);
		scene.add(this.propsGroup);
		scene.add(this.actorsGroup);
		scene.add(this.camerasGroup);

		this.gateCamera = new THREE.PerspectiveCamera();
		this.rebuildGrid(this.lightingPreset, this.showGrid);
		this.bindEvents();
		this.frames = viewportFrames(this.renderer.domElement, () => this.draw());
	}

	// ── rendering ────────────────────────────────────────────────

	private renderGate(aspect: DirectorAspectRatio): { width: number; height: number } {
		const size = new THREE.Vector2();
		this.renderer.getSize(size);
		const gate = computeCameraGateSize(size.x, size.y, aspect);
		this.gateCamera.copy(this.camera, false);
		this.gateCamera.setViewOffset(
			gate.width,
			gate.height,
			(gate.width - size.x) / 2,
			(gate.height - size.y) / 2,
			size.x,
			size.y,
		);
		this.renderer.render(this.scene!, this.gateCamera);
		return {
			width: (gate.width * this.renderer.domElement.width) / size.x,
			height: (gate.height * this.renderer.domElement.height) / size.y,
		};
	}

	private renderViewport(): void {
		const recording = this.recording;
		const aspect = recording?.aspectRatio ?? null;
		if (aspect) {
			const gate = this.renderGate(aspect);
			recording?.drawFrame(gate.width, gate.height);
		} else {
			this.renderer.render(this.scene!, this.camera);
		}
	}

	private draw(): void {
		if (this.isDestroyed) return;
		if (
			this.animTargetPos &&
			this.animTargetLook &&
			this.animStartPos &&
			this.animStartLook
		) {
			const t = Math.min(
				1,
				(performance.now() - this.animStartTime) / Math.max(1, this.animDurationMs),
			);
			const eased = t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
			this.camera.position.lerpVectors(this.animStartPos, this.animTargetPos, eased);
			this.orbit.target.lerpVectors(this.animStartLook, this.animTargetLook, eased);
			const nextFov = THREE.MathUtils.lerp(this.animStartFov, this.animTargetFov, eased);
			if (Math.abs(this.camera.fov - nextFov) > 0.01) {
				this.camera.fov = nextFov;
				this.camera.updateProjectionMatrix();
			}
			if (t >= 1) {
				this.animTargetPos = null;
				this.animTargetLook = null;
				this.animStartPos = null;
				this.animStartLook = null;
				if (this.animResolve) {
					const resolve = this.animResolve;
					this.animResolve = null;
					resolve();
				}
			}
		}
		this.orbit.update();
		if (this.viewMode === 'director') {
			for (const camObj of this.camerasGroup.children) {
				const isAttached = this.transform.object === camObj;
				camObj.visible = isAttached || camObj.position.distanceTo(this.camera.position) > 2.0;
			}
		}
		this.renderViewport();
		if (this.animTargetPos || this.recording) this.invalidate();
	}

	invalidate(): void {
		this.frames?.invalidate();
	}

	// ── events ───────────────────────────────────────────────────

	private bindEvents(): void {
		const canvas = this.renderer.domElement;
		const transform = this.transform;
		const orbit = this.orbit;

		const emitTransformFromObject = (obj: THREE.Object3D | undefined): void => {
			if (!obj) return;
			const kind = obj.userData?.entityKind as 'actor' | 'prop' | 'camera' | undefined;
			const entityId = obj.userData?.entityId as string | undefined;
			if (!kind || !entityId) return;
			const pos: [number, number, number] = [
				round3(obj.position.x),
				round3(obj.position.y),
				round3(obj.position.z),
			];
			const rot: [number, number, number] = [
				round3(obj.rotation.x),
				round3(obj.rotation.y),
				round3(obj.rotation.z),
			];
			const scl: [number, number, number] = [
				round3(Math.max(0.1, obj.scale.x)),
				round3(Math.max(0.1, obj.scale.y)),
				round3(Math.max(0.1, obj.scale.z)),
			];
			if (kind === 'actor') {
				this.callbacks.onActorTransform(entityId, {
					position: pos,
					rotation: rot,
					rotationY: rot[1],
					scale: scl,
				});
			} else if (kind === 'prop') {
				this.callbacks.onPropTransform(entityId, { position: pos, rotation: rot, scale: scl });
			} else if (kind === 'camera') {
				this.callbacks.onCameraPose(entityId, { position: pos });
			}
		};

		const handleDraggingChanged = (event: { value?: unknown }): void => {
			const dragging = Boolean(event.value);
			this.isTcDragging = dragging;
			orbit.enabled = !dragging;
			if (dragging) {
				this.callbacks.onGestureStart();
			} else {
				emitTransformFromObject(transform.object);
				this.callbacks.onGestureEnd();
			}
		};

		let lastObjectChangeEmit = 0;
		const handleObjectChange = (): void => {
			const now = performance.now();
			if (now - lastObjectChangeEmit > 45) {
				lastObjectChangeEmit = now;
				emitTransformFromObject(transform.object);
			}
		};

		transform.addEventListener('dragging-changed', handleDraggingChanged as never);
		transform.addEventListener('objectChange', handleObjectChange);

		const handleOrbitStart = (): void => {
			this.cancelAnim();
			if (this.viewMode === 'camera' && this.activeCameraId) {
				this.orbitGesture = true;
				this.callbacks.onGestureStart();
			}
		};
		const handleOrbitEnd = (): void => {
			if (this.viewMode === 'camera' && this.activeCameraId) {
				const pose = this.getPose();
				if (this.orbitGesture) this.callbacks.onGestureStart();
				this.callbacks.onCameraPose(this.activeCameraId, {
					position: pose.position,
					target: pose.target,
				});
				if (this.orbitGesture) {
					this.orbitGesture = false;
					this.callbacks.onGestureEnd();
				}
			} else if (this.viewMode === 'director') {
				this.directorPose = this.getPose();
			}
		};
		orbit.addEventListener('start', handleOrbitStart);
		orbit.addEventListener('end', handleOrbitEnd);

		// Click raycast selection (director view only)
		const raycaster = new THREE.Raycaster();
		const pointer = new THREE.Vector2();
		let downX = 0;
		let downY = 0;
		const handlePointerDown = (ev: PointerEvent): void => {
			downX = ev.clientX;
			downY = ev.clientY;
		};
		const handlePointerUp = (ev: PointerEvent): void => {
			if (ev.button !== 0) return;
			if (this.viewMode === 'camera') return;
			if (this.isTcDragging || transform.axis !== null) return;
			const dist = Math.hypot(ev.clientX - downX, ev.clientY - downY);
			if (dist > 5) return;
			const rect = canvas.getBoundingClientRect();
			if (rect.width <= 0 || rect.height <= 0) return;
			pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
			pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
			raycaster.setFromCamera(pointer, this.camera);
			const targets: THREE.Object3D[] = [
				...this.actorsGroup.children,
				...this.propsGroup.children,
				...this.camerasGroup.children,
			];
			const hits = raycaster.intersectObjects(targets, true);
			for (const hit of hits) {
				let curr: THREE.Object3D | null = hit.object;
				while (curr) {
					if (curr.userData?.entityKind && curr.userData?.entityId) {
						this.callbacks.onSelect({
							kind: curr.userData.entityKind as 'actor' | 'prop' | 'camera',
							id: String(curr.userData.entityId),
						});
						return;
					}
					curr = curr.parent;
				}
			}
			this.callbacks.onSelect(null);
		};
		canvas.addEventListener('pointerdown', handlePointerDown);
		canvas.addEventListener('pointerup', handlePointerUp);
		this.pointerCleanup = () => {
			canvas.removeEventListener('pointerdown', handlePointerDown);
			canvas.removeEventListener('pointerup', handlePointerUp);
		};

		this.resizeObserver = new ResizeObserver((entries) => {
			const entry = entries[0];
			if (!entry) return;
			const w = Math.max(Math.floor(entry.contentRect.width), 160);
			const h = Math.max(Math.floor(entry.contentRect.height), 120);
			this.camera.aspect = w / h;
			this.camera.updateProjectionMatrix();
			this.renderer.setSize(w, h, false);
			if (!document.hidden) this.renderViewport();
		});
		this.resizeObserver.observe(this.container);

		this.eventCleanup = () => {
			orbit.removeEventListener('start', handleOrbitStart);
			orbit.removeEventListener('end', handleOrbitEnd);
			transform.removeEventListener('dragging-changed', handleDraggingChanged as never);
			transform.removeEventListener('objectChange', handleObjectChange);
		};
	}

	private pointerCleanup: (() => void) | null = null;
	private eventCleanup: (() => void) | null = null;

	// ── lighting / backdrop / glb ────────────────────────────────

	setLighting(options: {
		lightingPreset: DirectorLightingPreset;
		keyLightAngle: number;
		ambientIntensity: number;
		showGrid: boolean;
	}): void {
		if (this.webglError || !this.scene) return;
		const { lightingPreset, keyLightAngle, ambientIntensity, showGrid } = options;
		this.lightingPreset = lightingPreset;
		this.showGrid = showGrid;
		const cfg = LIGHTING_CONFIGS[lightingPreset];
		if (!this.backdropTexture) {
			this.scene.background = new THREE.Color(cfg.background);
		}
		this.hemi.color.setHex(cfg.hemiSky);
		this.hemi.groundColor.setHex(cfg.hemiGround);
		this.hemi.intensity = cfg.hemiIntensity * ambientIntensity;

		const rad = THREE.MathUtils.degToRad(keyLightAngle);
		this.keyLight.color.setHex(cfg.keyColor);
		this.keyLight.intensity = cfg.keyIntensity;
		this.keyLight.position.set(Math.cos(rad) * 9, 9.5, Math.sin(rad) * 9);
		this.fillLight.color.setHex(cfg.fillColor);
		this.fillLight.intensity = cfg.fillIntensity;
		this.rimLight.color.setHex(cfg.rimColor);
		this.rimLight.intensity = cfg.rimIntensity;
		this.renderer.toneMappingExposure = cfg.exposure;
		this.rebuildGrid(lightingPreset, showGrid);
		this.invalidate();
	}

	private rebuildGrid(preset: DirectorLightingPreset, visible: boolean): void {
		if (!this.scene) return;
		if (this.grid) {
			this.scene.remove(this.grid);
			disposeObject3D(this.grid);
			this.grid = null;
		}
		const presetCfg = LIGHTING_CONFIGS[preset];
		const grid = new THREE.GridHelper(18, 36, presetCfg.gridCenter, presetCfg.gridLines);
		grid.position.y = -0.002;
		grid.visible = visible;
		this.scene.add(grid);
		this.grid = grid;
	}

	setBackdrop(url: string | null): void {
		if (this.webglError || !this.scene) return;
		if (!url) {
			if (this.backdropTexture) {
				this.backdropTexture.dispose();
				this.backdropTexture = null;
			}
			this.scene.background = new THREE.Color(LIGHTING_CONFIGS[this.lightingPreset].background);
			this.invalidate();
			return;
		}
		const loader = new THREE.TextureLoader();
		loader.load(
			url,
			(tex) => {
				if (this.isDestroyed) {
					tex.dispose();
					return;
				}
				if (this.backdropTexture) this.backdropTexture.dispose();
				tex.mapping = THREE.EquirectangularReflectionMapping;
				tex.colorSpace = THREE.SRGBColorSpace;
				this.backdropTexture = tex;
				if (this.scene) this.scene.background = tex;
				this.invalidate();
			},
			undefined,
			() => {
				/* keep the preset background on error */
			},
		);
	}

	setGlb(url: string | null): void {
		if (this.webglError || !this.scene) return;
		while (this.glbGroup.children.length > 0) {
			const child = this.glbGroup.children[0];
			this.glbGroup.remove(child);
			disposeObject3D(child);
		}
		this.invalidate();
		if (!url) {
			this.callbacks.onLoadStats?.({ meshes: 0, triangles: 0 });
			return;
		}
		const loader = new GLTFLoader();
		loader.load(
			url,
			(gltf) => {
				if (this.isDestroyed) {
					disposeObject3D(gltf.scene);
					return;
				}
				const root = gltf.scene;
				let meshes = 0;
				let triangles = 0;
				root.traverse((obj) => {
					const mesh = obj as THREE.Mesh;
					if (!mesh.isMesh) return;
					meshes += 1;
					mesh.castShadow = true;
					mesh.receiveShadow = true;
					const geom = mesh.geometry;
					if (geom) {
						if (geom.index) triangles += Math.round(geom.index.count / 3);
						else if (geom.attributes.position) {
							triangles += Math.round(geom.attributes.position.count / 3);
						}
					}
				});
				const box = new THREE.Box3().setFromObject(root);
				if (!box.isEmpty()) {
					const center = new THREE.Vector3();
					box.getCenter(center);
					root.position.set(-center.x, -box.min.y, -center.z);
				}
				this.glbGroup.add(root);
				this.invalidate();
				this.callbacks.onLoadStats?.({ meshes, triangles });
			},
			undefined,
			() => {
				if (!this.isDestroyed) this.callbacks.onLoadStats?.({ meshes: 0, triangles: 0 });
			},
		);
	}

	// ── entity sync ──────────────────────────────────────────────

	setSelection(selection: StageEngineSelection): void {
		this.selection = selection;
		this.syncTransformAttachment();
	}

	setViewMode(viewMode: StageEngineViewMode, activeCamera?: Stage3DCameraPin): void {
		if (this.webglError) return;
		this.viewMode = viewMode;
		this.activeCameraId = activeCamera?.id;
		this.camerasGroup.visible = viewMode === 'director';
		if (this.prevViewMode === 'director' && viewMode === 'camera') {
			this.directorPose = this.getPose();
		} else if (this.prevViewMode === 'camera' && viewMode === 'director') {
			void this.setPose(this.directorPose, true, 320);
		}
		this.prevViewMode = viewMode;
		if (viewMode === 'camera' && activeCamera) {
			const targetFov = activeCamera.focalLengthMm !== undefined
				? focalLengthToFov(activeCamera.focalLengthMm)
				: (activeCamera.fov ?? 45);
			const current = this.getPose();
			const samePose =
				Math.abs(current.position[0] - activeCamera.position[0]) < 0.01 &&
				Math.abs(current.position[1] - activeCamera.position[1]) < 0.01 &&
				Math.abs(current.position[2] - activeCamera.position[2]) < 0.01 &&
				Math.abs(current.target[0] - activeCamera.target[0]) < 0.01 &&
				Math.abs(current.target[1] - activeCamera.target[1]) < 0.01 &&
				Math.abs(current.target[2] - activeCamera.target[2]) < 0.01 &&
				Math.abs(current.fov - targetFov) < 0.2;
			if (!samePose) {
				void this.setPose(
					{ position: activeCamera.position, target: activeCamera.target, fov: targetFov },
					true,
					260,
				);
			}
		}
		this.syncTransformAttachment();
		this.invalidate();
	}

	/** Focus the active camera pin again (after its pose changed while in camera view). */
	focusCamera(camera: Stage3DCameraPin, animate = true): void {
		if (this.webglError) return;
		this.activeCameraId = camera.id;
		if (this.viewMode !== 'camera') return;
		const fov =
			camera.focalLengthMm !== undefined
				? focalLengthToFov(camera.focalLengthMm)
				: (camera.fov ?? 45);
		void this.setPose({ position: camera.position, target: camera.target, fov }, animate, 260);
	}

	setTransformMode(mode: StageEngineTransformMode): void {
		this.transformMode = mode;
		if (this.webglError) return;
		this.transform.setMode(mode);
		this.syncTransformAttachment();
	}

	syncActors(
		actors: Stage3DActor[],
		selection: StageEngineSelection,
		viewMode: StageEngineViewMode,
	): void {
		if (this.webglError || !this.scene) return;
		this.selection = selection;
		this.viewMode = viewMode;
		const activeIds = new Set(actors.map((a) => a.id));
		for (const [id, rig] of this.actorRigs.entries()) {
			if (!activeIds.has(id)) {
				if (this.transform.object === rig.root) this.transform.detach();
				this.actorsGroup.remove(rig.root);
				disposeObject3D(rig.root);
				this.actorRigs.delete(id);
			}
		}
		for (const actor of actors) {
			const isSel = selection?.kind === 'actor' && selection.id === actor.id;
			let rig = this.actorRigs.get(actor.id);
			if (
				!rig ||
				rig.labelText !== (actor.label || 'Actor') ||
				rig.accentColor !== (actor.color || '#22d3ee')
			) {
				if (rig) {
					const wasAttached = this.transform.object === rig.root;
					if (wasAttached) this.transform.detach();
					this.actorsGroup.remove(rig.root);
					disposeObject3D(rig.root);
				}
				rig = createArticulatedMannequin(actor, {
					selected: isSel,
					showLabel: viewMode === 'director',
				});
				this.actorsGroup.add(rig.root);
				this.actorRigs.set(actor.id, rig);
			} else {
				const skipTransform =
					this.isTcDragging &&
					this.selection?.kind === 'actor' &&
					this.selection.id === actor.id;
				if (!skipTransform) {
					updateMannequinTransform(rig, actor, {
						selected: isSel,
						showLabel: viewMode === 'director',
					});
				} else {
					rig.ringMat.opacity = isSel ? 0.92 : 0.44;
					rig.selectionRing.scale.setScalar(isSel ? 1.12 : 1.0);
					rig.labelSprite.visible = viewMode === 'director';
				}
				applyActorPose(rig, actor.posePreset, actor.poseJoints);
			}
		}
		this.syncTransformAttachment();
		this.invalidate();
	}

	/** Apply sampled actor poses during motion playback/recording (no creation). */
	applySampledActors(actors: Stage3DActor[]): void {
		if (this.webglError) return;
		for (const actor of actors) {
			const rig = this.actorRigs.get(actor.id);
			if (!rig) continue;
			updateMannequinTransform(rig, actor, { selected: false, showLabel: false });
			applyActorPose(rig, actor.posePreset, actor.poseJoints);
		}
	}

	syncProps(props: Stage3DProp[], selection: StageEngineSelection): void {
		if (this.webglError || !this.scene) return;
		this.selection = selection;
		const activeIds = new Set(props.map((p) => p.id));
		for (const [id, entry] of this.propObjects.entries()) {
			if (!activeIds.has(id)) {
				if (this.transform.object === entry.obj) this.transform.detach();
				this.propsGroup.remove(entry.obj);
				disposeObject3D(entry.obj);
				this.propObjects.delete(id);
			}
		}
		for (const prop of props) {
			const sig = `${prop.kind}|${prop.color}|${prop.glbPath ?? ''}`;
			const existing = this.propObjects.get(prop.id);
			if (!existing || existing.sig !== sig) {
				if (existing) {
					if (this.transform.object === existing.obj) this.transform.detach();
					this.propsGroup.remove(existing.obj);
					disposeObject3D(existing.obj);
				}
				if (prop.kind === 'glb' && prop.glbPath) {
					const holder = new THREE.Group();
					holder.userData = { entityKind: 'prop', entityId: prop.id };
					holder.position.set(...prop.position);
					holder.rotation.set(...prop.rotation);
					holder.scale.set(...prop.scale);
					holder.visible = prop.visible !== false;
					this.propsGroup.add(holder);
					this.propObjects.set(prop.id, { sig, obj: holder });
					const assetUrl = fileUrlForPath(prop.glbPath);
					if (assetUrl) {
						const lowerPath = prop.glbPath.toLowerCase();
						if (lowerPath.endsWith('.obj')) {
							const objLoader = new OBJLoader();
							objLoader.load(
								assetUrl,
								(loaded) => {
									if (
										this.isDestroyed ||
										this.propObjects.get(prop.id)?.obj !== holder
									) {
										disposeObject3D(loaded);
										return;
									}
									normalizeLoadedModel(loaded);
									loaded.traverse((c) => {
										c.userData = { entityKind: 'prop', entityId: prop.id };
									});
									holder.add(loaded);
									this.invalidate();
								},
								undefined,
								() => {},
							);
						} else {
							const gltfLoader = new GLTFLoader();
							gltfLoader.load(
								assetUrl,
								(gltf) => {
									if (
										this.isDestroyed ||
										this.propObjects.get(prop.id)?.obj !== holder
									) {
										disposeObject3D(gltf.scene);
										return;
									}
									const loaded = normalizeLoadedModel(gltf.scene);
									loaded.traverse((c) => {
										c.userData = { entityKind: 'prop', entityId: prop.id };
									});
									holder.add(loaded);
									this.invalidate();
								},
								undefined,
								() => {},
							);
						}
					}
				} else {
					const meshGroup = createProceduralPropMesh(prop);
					this.propsGroup.add(meshGroup);
					this.propObjects.set(prop.id, { sig, obj: meshGroup });
				}
			} else {
				const skipTransform =
					this.isTcDragging &&
					this.selection?.kind === 'prop' &&
					this.selection.id === prop.id;
				if (!skipTransform) {
					existing.obj.position.set(...prop.position);
					existing.obj.rotation.set(...prop.rotation);
					existing.obj.scale.set(...prop.scale);
				}
				existing.obj.visible = prop.visible !== false;
			}
		}
		this.syncTransformAttachment();
		this.invalidate();
	}

	syncCameras(
		cameras: Stage3DCameraPin[],
		activeCameraId: string | undefined,
		selection: StageEngineSelection,
		viewMode: StageEngineViewMode,
	): void {
		if (this.webglError || !this.scene) return;
		this.selection = selection;
		this.activeCameraId = activeCameraId;
		this.viewMode = viewMode;
		while (this.camerasGroup.children.length > 0) {
			const child = this.camerasGroup.children[0];
			this.camerasGroup.remove(child);
			disposeObject3D(child);
		}
		this.camerasGroup.visible = viewMode === 'director';
		const activeCamera = cameras.find((c) => c.id === activeCameraId) ?? cameras[0];
		for (const pin of cameras) {
			const isActive = pin.id === activeCamera?.id;
			const isSel = selection?.kind === 'camera' && selection.id === pin.id;
			this.camerasGroup.add(createCameraMarkerMesh(pin, isActive, isSel));
		}
		this.syncTransformAttachment();
		this.invalidate();
	}

	private syncTransformAttachment(): void {
		if (this.webglError) return;
		this.invalidate();
		const sel = this.selection;
		if (this.viewMode === 'camera' || !sel) {
			this.transform.detach();
			this.transform.enabled = false;
			this.transform.getHelper().visible = false;
			return;
		}
		let targetObj: THREE.Object3D | undefined;
		if (sel.kind === 'actor') targetObj = this.actorRigs.get(sel.id)?.root;
		else if (sel.kind === 'prop') targetObj = this.propObjects.get(sel.id)?.obj;
		else if (sel.kind === 'camera') {
			targetObj = this.camerasGroup.children.find((c) => c.userData?.entityId === sel.id);
		}
		if (targetObj && targetObj.visible) {
			this.transform.attach(targetObj);
			this.transform.enabled = true;
			this.transform.getHelper().visible = true;
		} else {
			this.transform.detach();
			this.transform.enabled = false;
			this.transform.getHelper().visible = false;
		}
	}

	// ── camera pose API ──────────────────────────────────────────

	getPose(): { position: [number, number, number]; target: [number, number, number]; fov: number } {
		if (this.webglError) {
			return {
				position: [...DEFAULT_DIRECTOR_POSE.position] as [number, number, number],
				target: [...DEFAULT_DIRECTOR_POSE.target] as [number, number, number],
				fov: 45,
			};
		}
		return {
			position: [
				round3(this.camera.position.x),
				round3(this.camera.position.y),
				round3(this.camera.position.z),
			],
			target: [round3(this.orbit.target.x), round3(this.orbit.target.y), round3(this.orbit.target.z)],
			fov: Math.round(this.camera.fov * 10) / 10,
		};
	}

	setPose(pose: Stage3DCameraPose, animate = true, durationMs = 360): Promise<void> {
		if (this.webglError) return Promise.resolve();
		this.cancelAnim();
		const destPos = new THREE.Vector3(...pose.position);
		const destLook = new THREE.Vector3(...pose.target);
		const nextFov =
			typeof pose.fov === 'number' && Number.isFinite(pose.fov)
				? THREE.MathUtils.clamp(pose.fov, 12, 110)
				: this.camera.fov;
		if (!animate) {
			this.camera.position.copy(destPos);
			this.orbit.target.copy(destLook);
			if (Math.abs(this.camera.fov - nextFov) > 0.01) {
				this.camera.fov = nextFov;
				this.camera.updateProjectionMatrix();
			}
			this.orbit.update();
			if (this.recording) this.renderViewport();
			this.invalidate();
			return Promise.resolve();
		}
		return new Promise<void>((resolve) => {
			this.animStartPos = this.camera.position.clone();
			this.animStartLook = this.orbit.target.clone();
			this.animTargetPos = destPos;
			this.animTargetLook = destLook;
			this.animStartFov = this.camera.fov;
			this.animTargetFov = nextFov;
			this.animStartTime = performance.now();
			this.animDurationMs = Math.max(120, durationMs);
			this.animResolve = resolve;
			this.invalidate();
		});
	}

	/** Immediate camera pose update during motion playback (no animation). */
	applyMotionCamera(pose: Stage3DCameraPose): void {
		if (this.webglError) return;
		this.cancelAnim();
		this.camera.position.set(...pose.position);
		this.orbit.target.set(...pose.target);
		const fov = THREE.MathUtils.clamp(pose.fov ?? this.camera.fov, 12, 110);
		if (Math.abs(this.camera.fov - fov) > 0.01) {
			this.camera.fov = fov;
			this.camera.updateProjectionMatrix();
		}
		this.orbit.update();
		this.invalidate();
	}

	private cancelAnim(): void {
		this.animStartPos = null;
		this.animStartLook = null;
		this.animTargetPos = null;
		this.animTargetLook = null;
		if (this.animResolve) {
			const resolve = this.animResolve;
			this.animResolve = null;
			resolve();
		}
	}

	resetView(): void {
		this.directorPose = { ...DEFAULT_DIRECTOR_POSE };
		void this.setPose(DEFAULT_DIRECTOR_POSE, true, 360);
	}

	snapDirectorAxis(axis: 'x' | '-x' | 'y' | 'z' | '-z' | 'reset'): void {
		if (this.webglError) return;
		if (axis === 'reset') {
			this.directorPose = { ...DEFAULT_DIRECTOR_POSE };
			void this.setPose(DEFAULT_DIRECTOR_POSE, true, 320);
			return;
		}
		const positions: Record<'x' | '-x' | 'y' | 'z' | '-z', [number, number, number]> = {
			x: [6.2, 1.3, 0],
			'-x': [-6.2, 1.3, 0],
			y: [0, 7.2, 0.15],
			z: [0, 1.3, 6.2],
			'-z': [0, 1.3, -6.2],
		};
		const pose: Stage3DCameraPose = {
			position: positions[axis],
			target: axis === 'y' ? [0, 0.8, 0] : [0, 1.0, 0],
			fov: 45,
		};
		this.directorPose = pose;
		void this.setPose(pose, true, 300);
	}

	focusObject(target: [number, number, number]): void {
		if (this.webglError) return;
		const curr = this.getPose();
		const offset: [number, number, number] = [
			curr.position[0] - curr.target[0],
			curr.position[1] - curr.target[1],
			curr.position[2] - curr.target[2],
		];
		const nextPose: Stage3DCameraPose = {
			position: [
				round3(target[0] + offset[0]),
				round3(target[1] + offset[1]),
				round3(target[2] + offset[2]),
			],
			target,
			fov: curr.fov,
		};
		void this.setPose(nextPose, true, 320);
	}

	// ── capture + recording ──────────────────────────────────────

	async captureView(options?: {
		pose?: Stage3DCameraPose;
		aspectRatio?: DirectorAspectRatio;
		hideHelpers?: boolean;
	}): Promise<Blob | null> {
		if (this.webglError) return null;
		const prevPose = this.getPose();
		const prevCamGroupVisible = this.camerasGroup.visible;
		const prevTcVisible = this.transform.getHelper().visible;
		try {
			if (options?.hideHelpers !== false) {
				this.camerasGroup.visible = false;
				this.transform.getHelper().visible = false;
			}
			if (options?.pose) {
				await this.setPose(options.pose, false);
			} else {
				this.orbit.update();
			}
			const srcCanvas = this.renderer.domElement;
			const targetAspect = options?.aspectRatio;
			const gate =
				targetAspect && (options?.pose || this.viewMode === 'camera')
					? this.renderGate(targetAspect)
					: null;
			if (!gate) this.renderer.render(this.scene!, this.camera);
			let blob: Blob | null = null;
			if (targetAspect) {
				const spec =
					ASPECT_RATIO_OPTIONS.find((o) => o.value === targetAspect) ?? ASPECT_RATIO_OPTIONS[0];
				const srcW = srcCanvas.width;
				const srcH = srcCanvas.height;
				const srcRatio = srcW / Math.max(1, srcH);
				const cropW = gate?.width ?? (srcRatio > spec.ratio ? Math.round(srcH * spec.ratio) : srcW);
				const cropH = gate?.height ?? (srcRatio > spec.ratio ? srcH : Math.round(srcW / spec.ratio));
				const sx = Math.round((srcW - cropW) / 2);
				const sy = Math.round((srcH - cropH) / 2);
				const out = document.createElement('canvas');
				const outMax = 1440;
				if (cropW >= cropH) {
					out.width = Math.min(cropW, outMax);
					out.height = Math.round(out.width / spec.ratio);
				} else {
					out.height = Math.min(cropH, outMax);
					out.width = Math.round(out.height * spec.ratio);
				}
				const ctx = out.getContext('2d');
				if (ctx) {
					ctx.drawImage(srcCanvas, sx, sy, cropW, cropH, 0, 0, out.width, out.height);
					blob = await new Promise<Blob | null>((res) => out.toBlob((b) => res(b), 'image/png', 1.0));
				}
			}
			if (!blob) {
				blob = await new Promise<Blob | null>((res) => srcCanvas.toBlob((b) => res(b), 'image/png', 1.0));
			}
			return blob;
		} finally {
			if (options?.pose) await this.setPose(prevPose, false);
			this.camerasGroup.visible = prevCamGroupVisible;
			this.transform.getHelper().visible = prevTcVisible;
			this.invalidate();
		}
	}

	private makeRecorderCanvas(aspectRatio: DirectorAspectRatio): {
		output: HTMLCanvasElement;
		ctx: CanvasRenderingContext2D;
		drawFrame: (width: number, height: number) => void;
	} | null {
		const spec =
			ASPECT_RATIO_OPTIONS.find((o) => o.value === aspectRatio) ?? ASPECT_RATIO_OPTIONS[0];
		// The upload transcoder scales widths below 1280; 1296 keeps portrait even & >=1280.
		const output = document.createElement('canvas');
		output.width = spec.value === '9:16' ? 1296 : 1280;
		output.height = 2 * Math.round(output.width / spec.ratio / 2);
		const ctx = output.getContext('2d', { alpha: false });
		if (!ctx) return null;
		const canvas = this.renderer.domElement;
		const drawFrame = (w: number, h: number): void => {
			ctx.drawImage(
				canvas,
				(canvas.width - w) / 2,
				(canvas.height - h) / 2,
				w,
				h,
				0,
				0,
				output.width,
				output.height,
			);
		};
		return { output, ctx, drawFrame };
	}

	async recordCameraMove(
		from: Stage3DCameraPose,
		to: Stage3DCameraPose,
		aspectRatio: DirectorAspectRatio,
		durationMs = 2800,
	): Promise<{ blob: Blob; mimeType: string } | null> {
		if (this.webglError) return null;
		const canvas = this.renderer.domElement;
		if (typeof canvas.captureStream !== 'function' || typeof MediaRecorder === 'undefined') {
			return null;
		}
		const made = this.makeRecorderCanvas(aspectRatio);
		if (!made) return null;
		const { output, drawFrame } = made;
		const chosenMime = preferredRecordingMime();
		const stream = output.captureStream(30);
		const prevPose = this.getPose();
		const prevCamGroupVisible = this.camerasGroup.visible;
		const prevTcVisible = this.transform.getHelper().visible;
		try {
			const chunks: BlobPart[] = [];
			const recorder = chosenMime
				? new MediaRecorder(stream, { mimeType: chosenMime, videoBitsPerSecond: 4_000_000 })
				: new MediaRecorder(stream, { videoBitsPerSecond: 4_000_000 });
			recorder.ondataavailable = (ev) => {
				if (ev.data && ev.data.size > 0) chunks.push(ev.data);
			};
			const stopped = new Promise<Blob | null>((resolve) => {
				recorder.onstop = () => {
					if (chunks.length === 0) {
						resolve(null);
						return;
					}
					resolve(new Blob(chunks, { type: recorder.mimeType || chosenMime || 'video/webm' }));
				};
				recorder.onerror = () => resolve(null);
			});
			this.camerasGroup.visible = false;
			this.transform.getHelper().visible = false;
			this.recording = { aspectRatio, drawFrame };
			await this.setPose(from, false);
			recorder.start(100);
			await new Promise<void>((r) => window.setTimeout(r, 120));
			if (!this.isDestroyed) await this.setPose(to, true, durationMs);
			await new Promise<void>((r) => window.setTimeout(r, 180));
			if (recorder.state !== 'inactive') recorder.stop();
			const blob = await stopped;
			return blob ? { blob, mimeType: blob.type || chosenMime || 'video/webm' } : null;
		} finally {
			this.recording = null;
			for (const track of stream.getTracks()) track.stop();
			if (!this.isDestroyed) {
				this.camerasGroup.visible = prevCamGroupVisible;
				this.transform.getHelper().visible = prevTcVisible;
				await this.setPose(prevPose, false);
			}
		}
	}

	/**
	 * Calliope: record the keyframe timeline (actor tracks + camera track) for
	 * `durationSec` seconds. `sample(t)` returns the actors at time t and an
	 * optional camera pose; the gate aspect is held for the whole clip.
	 */
	async recordMotion(
		durationSec: number,
		aspectRatio: DirectorAspectRatio,
		sample: (time: number) => { actors: Stage3DActor[]; camera: Stage3DCameraPose | null },
	): Promise<{ blob: Blob; mimeType: string } | null> {
		if (this.webglError) return null;
		const canvas = this.renderer.domElement;
		if (typeof canvas.captureStream !== 'function' || typeof MediaRecorder === 'undefined') {
			return null;
		}
		const made = this.makeRecorderCanvas(aspectRatio);
		if (!made) return null;
		const { output, drawFrame } = made;
		const chosenMime = preferredRecordingMime();
		const stream = output.captureStream(30);
		const prevPose = this.getPose();
		const prevCamGroupVisible = this.camerasGroup.visible;
		const prevTcVisible = this.transform.getHelper().visible;
		const duration = Math.max(0.5, Math.min(60, durationSec));
		try {
			const chunks: BlobPart[] = [];
			const recorder = chosenMime
				? new MediaRecorder(stream, { mimeType: chosenMime, videoBitsPerSecond: 4_000_000 })
				: new MediaRecorder(stream, { videoBitsPerSecond: 4_000_000 });
			recorder.ondataavailable = (ev) => {
				if (ev.data && ev.data.size > 0) chunks.push(ev.data);
			};
			const stopped = new Promise<Blob | null>((resolve) => {
				recorder.onstop = () => {
					if (chunks.length === 0) {
						resolve(null);
						return;
					}
					resolve(new Blob(chunks, { type: recorder.mimeType || chosenMime || 'video/webm' }));
				};
				recorder.onerror = () => resolve(null);
			});
			this.camerasGroup.visible = false;
			this.transform.getHelper().visible = false;
			this.transform.detach();
			this.recording = { aspectRatio, drawFrame };
			this.applyFrameAt(sample, 0);
			recorder.start(100);
			const startedAt = performance.now();
			await new Promise<void>((resolve) => {
				const step = () => {
					if (this.isDestroyed) {
						resolve();
						return;
					}
					const elapsed = (performance.now() - startedAt) / 1000;
					const t = Math.min(duration, elapsed);
					this.applyFrameAt(sample, t);
					this.renderViewport();
					if (elapsed >= duration) {
						resolve();
						return;
					}
					requestAnimationFrame(step);
				};
				requestAnimationFrame(step);
			});
			await new Promise<void>((r) => window.setTimeout(r, 120));
			if (recorder.state !== 'inactive') recorder.stop();
			const blob = await stopped;
			return blob ? { blob, mimeType: blob.type || chosenMime || 'video/webm' } : null;
		} finally {
			this.recording = null;
			for (const track of stream.getTracks()) track.stop();
			if (!this.isDestroyed) {
				this.camerasGroup.visible = prevCamGroupVisible;
				this.transform.getHelper().visible = prevTcVisible;
				await this.setPose(prevPose, false);
			}
		}
	}

	private applyFrameAt(
		sample: (time: number) => { actors: Stage3DActor[]; camera: Stage3DCameraPose | null },
		time: number,
	): void {
		const frame = sample(time);
		this.applySampledActors(frame.actors);
		if (frame.camera) {
			this.camera.position.set(...frame.camera.position);
			this.orbit.target.set(...frame.camera.target);
			const fov = THREE.MathUtils.clamp(frame.camera.fov ?? this.camera.fov, 12, 110);
			if (Math.abs(this.camera.fov - fov) > 0.01) {
				this.camera.fov = fov;
				this.camera.updateProjectionMatrix();
			}
			this.orbit.update();
		}
	}

	// ── teardown ─────────────────────────────────────────────────

	destroy(): void {
		if (this.isDestroyed) return;
		this.isDestroyed = true;
		this.cancelAnim();
		this.frames?.dispose();
		this.frames = null;
		this.resizeObserver?.disconnect();
		this.resizeObserver = null;
		this.pointerCleanup?.();
		this.pointerCleanup = null;
		this.eventCleanup?.();
		this.eventCleanup = null;
		if (this.webglError) return;
		this.orbit.removeEventListener('change', this.onOrbitChange);
		this.transform.removeEventListener('change', this.onTransformChange);
		this.transform.detach();
		this.transform.dispose();
		this.orbit.dispose();
		if (this.grid) disposeObject3D(this.grid);
		if (this.backdropTexture) this.backdropTexture.dispose();
		disposeObject3D(this.glbGroup);
		disposeObject3D(this.propsGroup);
		disposeObject3D(this.actorsGroup);
		disposeObject3D(this.camerasGroup);
		this.renderer.dispose();
		this.renderer.forceContextLoss();
		if (this.renderer.domElement.parentNode === this.container) {
			this.container.removeChild(this.renderer.domElement);
		}
		this.scene = null;
	}

	private onOrbitChange = (): void => {
		this.invalidate();
	};
	private onTransformChange = (): void => {
		this.invalidate();
	};
}

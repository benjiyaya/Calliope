<script lang="ts">
	/**
	 * Rendered inside <SvelteFlow> — hands the flow API (fitView, zoom, screen
	 * projection) to the surrounding workspace, which renders the chrome
	 * outside the flow container.
	 */
	import { useSvelteFlow } from '@xyflow/svelte';

	export interface FlowApi {
		fitView: (options?: { padding?: number; duration?: number }) => Promise<boolean>;
		zoomIn: () => Promise<boolean>;
		zoomOut: () => Promise<boolean>;
		screenToFlowPosition: (pos: { x: number; y: number }) => { x: number; y: number };
		setViewport: (viewport: { x: number; y: number; zoom: number }, options?: { duration?: number }) => Promise<boolean>;
		getViewport: () => { x: number; y: number; zoom: number };
	}

	interface Props {
		onready: (api: FlowApi) => void;
	}

	let { onready }: Props = $props();

	const flow = useSvelteFlow();

	$effect(() => {
		onready({
			fitView: (options) => flow.fitView({ padding: 0.2, ...options }),
			zoomIn: () => flow.zoomIn({ duration: 160 }),
			zoomOut: () => flow.zoomOut({ duration: 160 }),
			screenToFlowPosition: (pos) => flow.screenToFlowPosition(pos),
			setViewport: (viewport, options) => flow.setViewport(viewport, options),
			getViewport: () => flow.getViewport(),
		});
	});
</script>

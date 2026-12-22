<script lang="ts">
	/**
	 * Connection line while dragging a wire: an animated flowing dash overlay
	 * on the base bezier (ported behavior from opentv's `FlowingConnectionLine`).
	 */
	import { getBezierPath, type Position } from '@xyflow/svelte';

	interface Props {
		fromX: number;
		fromY: number;
		fromPosition: Position;
		toX: number;
		toY: number;
		toPosition: Position;
		connectionLineStyle?: string;
	}

	let { fromX, fromY, fromPosition, toX, toY, toPosition, connectionLineStyle }: Props = $props();

	const path = $derived(
		getBezierPath({
			sourceX: fromX,
			sourceY: fromY,
			sourcePosition: fromPosition,
			targetX: toX,
			targetY: toY,
			targetPosition: toPosition,
		})[0],
	);
</script>

<g class="cv-connection-line">
	<path d={path} fill="none" class="base" style={connectionLineStyle ?? ''} />
	<path d={path} fill="none" class="flow" />
</g>

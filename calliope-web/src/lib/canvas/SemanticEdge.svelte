<script lang="ts">
	/**
	 * Semantic edge — a role-labeled, channel-colored wire between canvas cards
	 * (data edges) or an annotation note (link edges). Ported behavior from
	 * opentv's `edges/SemanticEdge.tsx`: role color channel, label chip at the
	 * midpoint, hover delete on the chip. Link edges show their label and can be
	 * renamed from the context menu.
	 */
	import { BaseEdge, getBezierPath, type EdgeProps } from '@xyflow/svelte';
	import { t } from '$lib/i18n.svelte';

	interface EdgeData extends Record<string, unknown> {
		storedEdgeId?: number;
		edgeKind?: 'data' | 'link';
		dstRole?: string;
		label?: string;
		onDelete?: () => void;
	}

	interface Props extends EdgeProps {
		data?: EdgeData;
		selected?: boolean;
	}

	let {
		id,
		sourceX,
		sourceY,
		targetX,
		targetY,
		sourcePosition,
		targetPosition,
		data,
		selected = false,
	}: Props = $props();

	const path = $derived(
		getBezierPath({ sourceX, sourceY, sourcePosition, targetX, targetY, targetPosition })[0],
	);
	const kind = $derived(data?.edgeKind ?? 'data');
	const role = $derived(data?.dstRole ?? '');
	const label = $derived(
		kind === 'link' ? (data?.label || t('canvas.edgeLinkLabel')) : role || 'data',
	);

	const ROLE_COLORS: Record<string, string> = {
		prompt: '#f5b942',
		character: '#fb7185',
		location: '#34d399',
		image: '#7dd3fc',
		negative: '#a78bfa',
		audio: '#fb923c',
		video: '#22d3ee',
	};
	const color = $derived(kind === 'link' ? '#d4b46a' : (ROLE_COLORS[role] ?? '#8b87c9'));
	const midX = $derived((sourceX + targetX) / 2);
	const midY = $derived((sourceY + targetY) / 2);
</script>

<BaseEdge
	{id}
	{path}
	style={`stroke: ${color}; stroke-width: ${selected ? 2.6 : 1.6}px; ${
		kind === 'link' ? 'stroke-dasharray: 6 4;' : ''
	} opacity: ${selected ? 1 : 0.85};`}
/>
<foreignObject
	x={midX - 100}
	y={midY - 14}
	width="200"
	height="28"
	style="overflow: visible; pointer-events: none;"
>
	<div xmlns="http://www.w3.org/1999/xhtml" class="cv-edge-label-wrap">
		<div
			class={['cv-edge-chip', { link: kind === 'link', selected }]}
			style={`--cv-edge-color: ${color};`}
			data-testid="canvas-edge-chip"
			data-edge-id={id}
		>
			<span class="label">{label}</span>
			{#if data?.onDelete}
				<button
					type="button"
					class="del nodrag nopan"
					title={t('canvas.deleteEdge')}
					aria-label={t('canvas.deleteEdge')}
					onclick={(e) => {
						e.stopPropagation();
						data?.onDelete?.();
					}}>×</button
				>
			{/if}
		</div>
	</div>
</foreignObject>

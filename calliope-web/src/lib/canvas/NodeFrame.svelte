<script lang="ts">
	/**
	 * One card chrome for every canvas node kind (entity / artifact / workflow /
	 * stage), ported from opentv's `nodes/NodeFrame.tsx` conventions: eyebrow
	 * row (kind chip + title + status), media stage (children snippet), hover
	 * toolbar (NodeActions), status overlay, kind/size badge.
	 */
	import { Handle, Position } from '@xyflow/svelte';
	import type { Snippet } from 'svelte';
	import { t } from '$lib/i18n.svelte';
	import NodeActions from './NodeActions.svelte';

	interface Props {
		nodeId?: number;
		/** data-testid for the card root (stage cards keep 'stage-card'). */
		testId?: string;
		title: string;
		kind: 'entity' | 'image' | 'video' | 'workflow' | 'stage';
		kindLabel?: string;
		status?: string;
		busy?: boolean;
		sizeLabel?: string | null;
		selected?: boolean;
		/** Handle wiring: media/entity/stage/workflow cards. */
		sourceHandleId?: string | null;
		targetHandleId?: string | null;
		targetConnectable?: boolean;
		onOpen?: () => void;
		onRun?: () => void;
		runDisabled?: boolean;
		onDuplicate?: () => void;
		onDelete?: () => void;
		children: Snippet;
		footer?: Snippet;
		badge?: Snippet;
	}

	let {
		nodeId,
		testId = 'canvas-node',
		title,
		kind,
		kindLabel,
		status,
		busy = false,
		sizeLabel = null,
		selected = false,
		sourceHandleId = null,
		targetHandleId = null,
		targetConnectable = true,
		onOpen,
		onRun,
		runDisabled = false,
		onDuplicate,
		onDelete,
		children,
		footer,
		badge,
	}: Props = $props();

	const running = $derived(busy || status === 'running' || status === 'pending');
	const failed = $derived(status === 'failed');
</script>

<div
	class={['cv-node', `cv-node-${kind}`, { selected, running, failed }]}
	data-testid={testId}
	data-node-id={nodeId}
>
	{#if sourceHandleId}
		<Handle type="source" position={Position.Right} id={sourceHandleId} />
	{/if}
	{#if targetHandleId}
		<Handle
			type="target"
			position={Position.Left}
			id={targetHandleId}
			isConnectable={targetConnectable}
		/>
	{/if}

	<header class="cv-node-eyebrow">
		<span class="cv-node-kind">{kindLabel ?? kind}</span>
		<span class="cv-node-title" title={title}>{title}</span>
		{#if running}
			<span class="cv-node-status run">{t('canvas.running')}</span>
		{:else if failed}
			<span class="cv-node-status fail">{t('canvas.failed')}</span>
		{/if}
	</header>

	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<div class="cv-node-body" ondblclick={() => onOpen?.()}>
		{@render children()}
	</div>

	{#if footer}
		<div class="cv-node-footer">{@render footer()}</div>
	{/if}

	{#if sizeLabel}
		<span class="cv-node-size">{sizeLabel}</span>
	{/if}
	{#if badge}
		{@render badge()}
	{/if}
	{#if running}
		<div class="cv-node-running" aria-hidden="true"><span></span></div>
	{/if}

	<NodeActions
		{onOpen}
		{onRun}
		{runDisabled}
		{onDuplicate}
		{onDelete}
	/>
</div>

<style>
	.cv-node {
		position: relative;
		width: 232px;
		background: var(--bg-surface);
		border: 1px solid var(--border);
		border-radius: 12px;
		overflow: visible;
		transition:
			border-color 0.15s,
			box-shadow 0.15s;
	}
	.cv-node-workflow {
		border-color: color-mix(in srgb, var(--edge, #7dd3fc) 40%, transparent);
	}
	.cv-node-stage {
		border-color: color-mix(in srgb, #22d3ee 35%, transparent);
	}
	.cv-node:hover {
		border-color: color-mix(in srgb, var(--border) 60%, var(--text-secondary));
	}
	.cv-node.selected {
		border-color: var(--accent);
		box-shadow:
			0 0 0 1px var(--accent),
			0 0 30px var(--accent-glow);
	}
	.cv-node.running {
		border-color: color-mix(in srgb, var(--edge, #7dd3fc) 70%, transparent);
		box-shadow: 0 0 18px color-mix(in srgb, var(--edge, #7dd3fc) 25%, transparent);
	}
	.cv-node.failed {
		border-color: color-mix(in srgb, #e5697a 70%, transparent);
	}
	.cv-node :global(.svelte-flow__handle) {
		width: 9px;
		height: 9px;
		background: #8b87c9;
		border: none;
	}
	.cv-node-workflow :global(.svelte-flow__handle) {
		background: rgba(125, 211, 252, 0.65);
	}
	.cv-node-eyebrow {
		display: flex;
		align-items: center;
		gap: 7px;
		padding: 8px 10px;
		min-width: 0;
	}
	.cv-node-kind {
		font-size: 9px;
		letter-spacing: 0.06em;
		text-transform: uppercase;
		color: var(--text-secondary);
		border: 1px solid var(--border);
		border-radius: 999px;
		padding: 1px 6px;
		flex-shrink: 0;
	}
	.cv-node-title {
		flex: 1;
		min-width: 0;
		font-size: 12px;
		font-weight: 500;
		color: var(--text-primary);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.cv-node-status {
		font-size: 9.5px;
		padding: 2px 6px;
		border-radius: 999px;
		flex-shrink: 0;
	}
	.cv-node-status.run {
		color: #bae6fd;
		background: rgba(12, 74, 110, 0.6);
	}
	.cv-node-status.fail {
		color: #fecaca;
		background: rgba(127, 29, 29, 0.5);
	}
	.cv-node-body {
		border-radius: 0 0 12px 12px;
		overflow: hidden;
	}
	.cv-node-workflow .cv-node-body,
	.cv-node-stage .cv-node-body {
		border-radius: 0;
	}
	.cv-node-footer {
		padding: 0 10px 10px;
	}
	.cv-node-size {
		position: absolute;
		left: 10px;
		bottom: 8px;
		font-size: 8.5px;
		font-weight: 600;
		color: var(--text-muted);
		background: rgba(0, 0, 0, 0.55);
		padding: 1px 5px;
		border-radius: 999px;
		pointer-events: none;
	}
	.cv-node-running {
		position: absolute;
		inset: 0;
		border-radius: 12px;
		overflow: hidden;
		pointer-events: none;
	}
	.cv-node-running span {
		position: absolute;
		inset: 0;
		background: linear-gradient(
			100deg,
			transparent 20%,
			color-mix(in srgb, var(--edge, #7dd3fc) 14%, transparent) 45%,
			transparent 70%
		);
		animation: cv-sweep 1.6s linear infinite;
	}
	@keyframes cv-sweep {
		from {
			transform: translateX(-100%);
		}
		to {
			transform: translateX(100%);
		}
	}
	:global(.cv-node-actions) {
		position: absolute;
		right: 0;
		top: -36px;
		display: flex;
		gap: 2px;
		padding: 3px;
		border-radius: 8px;
		background: var(--bg-elevated);
		border: 1px solid var(--border);
		box-shadow: 0 6px 18px rgba(0, 0, 0, 0.4);
		opacity: 0;
		pointer-events: none;
		transition: opacity 0.12s;
		z-index: 5;
	}
	.cv-node:hover :global(.cv-node-actions),
	.cv-node.selected :global(.cv-node-actions),
	.cv-node:focus-within :global(.cv-node-actions) {
		opacity: 1;
		pointer-events: auto;
	}
	:global(.cv-node-actions button) {
		width: 24px;
		height: 24px;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		border: 0;
		border-radius: 6px;
		background: transparent;
		color: var(--text-secondary);
		cursor: pointer;
	}
	:global(.cv-node-actions button:hover:not(:disabled)) {
		background: var(--bg-surface);
		color: var(--text-primary);
	}
	:global(.cv-node-actions button:disabled) {
		opacity: 0.4;
		cursor: default;
	}
	:global(.cv-node-actions button.danger:hover) {
		color: #e5697a;
	}
</style>

<script lang="ts">
	import type { Node, NodeProps } from '@xyflow/svelte';
	import { t } from '$lib/i18n.svelte';
	import NodeFrame from './NodeFrame.svelte';

	interface WorkflowNodeData extends Record<string, unknown> {
		canvasNodeId: number;
		/** Card title (the node's own title, falling back to the workflow name). */
		title: string;
		/** Workflow name resolved from the workflows list (secondary line). */
		workflowName?: string;
		workflowId: number;
		status: string;
		/** Data-edge roles wired into this node, in edge order. */
		roles: string[];
		/** Disabled while the tracked job is queued/running. */
		busy: boolean;
		onRun?: () => void;
		onDuplicate?: () => void;
		onDelete?: () => void;
	}

	type WorkflowNodeType = Node<WorkflowNodeData, 'workflow'>;

	let { data, selected }: NodeProps<WorkflowNodeType> = $props();
</script>

<NodeFrame
	nodeId={data.canvasNodeId}
	title={data.title}
	kind="workflow"
	kindLabel="workflow"
	status={data.status}
	busy={data.busy}
	{selected}
	sourceHandleId="asset"
	targetHandleId="in"
	onRun={() => data.onRun?.()}
	runDisabled={data.busy || data.status === 'running' || data.status === 'pending'}
	onDuplicate={data.onDuplicate}
	onDelete={data.onDelete}
>
	{#snippet footer()}
		{#if data.roles.length > 0}
			<ul class="roles">
				{#each data.roles as role (role)}
					<li><span class="role-chip">{role}</span></li>
				{/each}
			</ul>
		{:else}
			<span class="empty">{t('canvas.noRefsWired')}</span>
		{/if}
	{/snippet}
	<span class="workflow-body">
		{#if data.workflowName && data.workflowName !== data.title}
			<span class="workflow-name" title={data.workflowName}>{data.workflowName}</span>
		{/if}
		{t('canvas.workflowHint')}
	</span>
</NodeFrame>

<style>
	.workflow-body {
		display: block;
		padding: 2px 10px 8px;
		font-size: 10.5px;
		color: var(--text-muted);
	}
	.workflow-name {
		display: block;
		margin-bottom: 2px;
		font-size: 10px;
		color: var(--text-secondary);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.roles {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
	}
	.role-chip {
		font-size: 9.5px;
		color: var(--text-secondary);
		background: var(--bg-elevated);
		border: 1px solid var(--border);
		border-radius: 999px;
		padding: 1px 7px;
	}
	.empty {
		font-size: 10px;
		letter-spacing: 0.06em;
		text-transform: uppercase;
		color: var(--text-muted);
	}
</style>

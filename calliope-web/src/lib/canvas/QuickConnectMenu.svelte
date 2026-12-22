<script lang="ts">
	/**
	 * Quick-connect menu, opened at a drop point:
	 * - dropped a wire on empty canvas → pick a workflow to spawn (already wired)
	 *   or an existing workflow node, then a data role / link note;
	 * - dropped a wire on a workflow node (or chose a target) → pick a data role
	 *   (prompt / character / location / image / negative / audio / video) or
	 *   write a link annotation.
	 */
	import { t } from '$lib/i18n.svelte';
	import type { WorkflowOption } from '$lib/agentComposer';
	import { EDGE_ROLES } from './graph.svelte';
	import { placeMenuAt } from './layout';

	export interface QuickConnectState {
		mode: 'connect' | 'drop';
		x: number;
		y: number;
		sourceNodeId: number | null;
		targetNodeId?: number | null;
		sourceTitle?: string;
		targetTitle?: string;
	}

	interface Props {
		state: QuickConnectState | null;
		workflows: WorkflowOption[];
		targets: { id: number; title: string }[];
		viewport: { w: number; h: number };
		onClose: () => void;
		onPickRole: (sourceId: number, targetId: number, role: string) => void;
		onPickLink: (sourceId: number, targetId: number, label: string) => void;
		onSpawnWorkflow: (workflowId: number) => void;
		onPickTarget: (targetId: number) => void;
		onAddStage: () => void;
	}

	let {
		state: qc,
		workflows,
		targets,
		viewport,
		onClose,
		onPickRole,
		onPickLink,
		onSpawnWorkflow,
		onPickTarget,
		onAddStage,
	}: Props = $props();

	let el: HTMLDivElement | undefined = $state();
	let search = $state('');
	let linkLabel = $state('');
	let stage = $state<'root' | 'targets' | 'roles'>('root');

	$effect(() => {
		const current = qc;
		if (!current) return;
		search = '';
		linkLabel = '';
		stage = current.mode === 'connect' && current.targetNodeId != null ? 'roles' : 'root';
		const onDown = (e: PointerEvent) => {
			if (el && e.target instanceof Node && el.contains(e.target)) return;
			onClose();
		};
		const onKey = (e: KeyboardEvent) => {
			if (e.key === 'Escape') onClose();
		};
		window.addEventListener('pointerdown', onDown, true);
		window.addEventListener('keydown', onKey);
		return () => {
			window.removeEventListener('pointerdown', onDown, true);
			window.removeEventListener('keydown', onKey);
		};
	});

	const filtered = $derived(
		workflows.filter((w) => !search.trim() || w.name.toLowerCase().includes(search.trim().toLowerCase())),
	);
	const size = $derived(
		stage === 'roles' ? { w: 280, h: 270 } : stage === 'targets' ? { w: 260, h: 300 } : { w: 280, h: 360 },
	);
	const pos = $derived(qc ? placeMenuAt({ x: qc.x, y: qc.y }, size, viewport) : null);
	const sourceId = $derived(qc?.sourceNodeId ?? null);
	const targetId = $derived(qc?.targetNodeId ?? null);
</script>

{#if qc && pos}
	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<div
		bind:this={el}
		class="cv-quick"
		style={`left:${pos.x}px;top:${pos.y}px`}
		role="dialog"
		aria-label={t('canvas.quickConnect')}
		data-testid="quick-connect-menu"
		data-stage={stage}
	>
		{#if stage === 'roles' && sourceId != null && targetId != null}
			<div class="cv-quick-title">
				{t('canvas.connectTitle')}
				<span class="cv-quick-sub">{qc.sourceTitle ?? sourceId} → {qc.targetTitle ?? targetId}</span>
			</div>
			<div class="cv-quick-section">{t('canvas.edgeDataRole')}</div>
			<div class="cv-quick-roles">
				{#each EDGE_ROLES as role (role)}
					<button
						type="button"
						class="cv-quick-role"
						data-testid={`quick-role-${role}`}
						onclick={() => {
							onPickRole(sourceId, targetId, role);
							onClose();
						}}>{role}</button
					>
				{/each}
			</div>
			<div class="cv-quick-section">{t('canvas.edgeLinkLabel')}</div>
			<div class="cv-quick-row">
				<input
					class="cv-quick-input"
					maxlength="80"
					placeholder={t('canvas.edgeLinkPlaceholder')}
					bind:value={linkLabel}
					onkeydown={(e) => {
						if (e.key === 'Enter' && linkLabel.trim()) {
							onPickLink(sourceId, targetId, linkLabel.trim());
							onClose();
						}
					}}
				/>
				<button
					type="button"
					class="cv-quick-go"
					data-testid="quick-link-create"
					disabled={!linkLabel.trim()}
					onclick={() => {
						onPickLink(sourceId, targetId, linkLabel.trim());
						onClose();
					}}>{t('canvas.edgeLinkCreate')}</button
				>
			</div>
			<button type="button" class="cv-quick-cancel" onclick={onClose}>{t('common.cancel')}</button>
		{:else if stage === 'targets'}
			<div class="cv-quick-title">{t('canvas.pickTargetTitle')}</div>
			<div class="cv-quick-list">
				{#each targets as target (target.id)}
					<button
						type="button"
						class="cv-quick-item"
						onclick={() => {
							if (sourceId != null) onPickTarget(target.id);
						}}>{target.title}</button
					>
				{:else}
					<span class="cv-quick-empty">{t('canvas.menu.noWorkflows')}</span>
				{/each}
			</div>
			<button type="button" class="cv-quick-cancel" onclick={onClose}>{t('common.cancel')}</button>
		{:else}
			<div class="cv-quick-title">
				{t('canvas.dropWireTitle')}
				{#if qc.sourceTitle}<span class="cv-quick-sub">{qc.sourceTitle}</span>{/if}
			</div>
			<input
				class="cv-quick-input"
				placeholder={t('canvas.menu.searchWorkflows')}
				bind:value={search}
			/>
			<div class="cv-quick-list">
				{#each filtered.slice(0, 8) as wf (wf.id)}
					<button
						type="button"
						class="cv-quick-item"
						data-testid={`quick-spawn-${wf.id}`}
						onclick={() => onSpawnWorkflow(wf.id)}>{t('canvas.spawnAndConnect', { name: wf.name })}</button
					>
				{:else}
					<span class="cv-quick-empty">{t('canvas.menu.noWorkflows')}</span>
				{/each}
			</div>
			<div class="cv-quick-row">
				<button type="button" class="cv-quick-item" onclick={() => (stage = 'targets')}>
					{t('canvas.connectToExisting')}
				</button>
				<button type="button" class="cv-quick-item" onclick={onAddStage}>
					{t('canvas.addStage')}
				</button>
			</div>
			<button type="button" class="cv-quick-cancel" onclick={onClose}>{t('common.cancel')}</button>
		{/if}
	</div>
{/if}

<style>
	.cv-quick {
		position: fixed;
		z-index: 60;
		width: 280px;
		display: flex;
		flex-direction: column;
		gap: 6px;
		padding: 9px;
		background: var(--bg-elevated);
		border: 1px solid color-mix(in srgb, var(--accent) 45%, var(--border));
		border-radius: 12px;
		box-shadow: 0 18px 48px rgba(0, 0, 0, 0.5);
		font-size: 12px;
		color: var(--text-primary);
	}
	.cv-quick-title {
		display: flex;
		flex-direction: column;
		gap: 2px;
		font-weight: 600;
		font-size: 12.5px;
	}
	.cv-quick-sub {
		font-weight: 500;
		font-size: 11px;
		color: var(--text-secondary);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.cv-quick-section {
		font-size: 10.5px;
		font-weight: 600;
		letter-spacing: 0.04em;
		text-transform: uppercase;
		color: var(--text-muted);
		margin-top: 2px;
	}
	.cv-quick-roles {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
	}
	.cv-quick-role {
		height: 24px;
		padding: 0 9px;
		border-radius: 999px;
		border: 1px solid var(--border);
		background: var(--bg-surface);
		color: var(--text-primary);
		font: inherit;
		font-size: 11px;
		cursor: pointer;
	}
	.cv-quick-role:hover {
		border-color: var(--accent);
	}
	.cv-quick-row {
		display: flex;
		gap: 5px;
	}
	.cv-quick-input {
		flex: 1;
		min-width: 0;
		height: 27px;
		padding: 0 8px;
		border: 1px solid var(--border);
		border-radius: 7px;
		background: var(--bg-surface);
		color: var(--text-primary);
		font: inherit;
		font-size: 12px;
		outline: none;
	}
	.cv-quick-input:focus {
		border-color: var(--accent);
	}
	.cv-quick-go {
		height: 27px;
		padding: 0 9px;
		border-radius: 7px;
		border: 0;
		background: var(--accent);
		color: #fff;
		font: inherit;
		font-size: 11.5px;
		font-weight: 600;
		cursor: pointer;
	}
	.cv-quick-go:disabled {
		opacity: 0.45;
		cursor: default;
	}
	.cv-quick-list {
		display: flex;
		flex-direction: column;
		gap: 1px;
		max-height: 170px;
		overflow-y: auto;
	}
	.cv-quick-item {
		height: 27px;
		padding: 0 8px;
		border: 0;
		border-radius: 6px;
		background: transparent;
		color: var(--text-primary);
		font: inherit;
		font-size: 12px;
		text-align: left;
		cursor: pointer;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		flex: 1;
	}
	.cv-quick-item:hover {
		background: var(--bg-surface);
	}
	.cv-quick-empty {
		padding: 4px 6px;
		color: var(--text-muted);
		font-size: 11px;
	}
	.cv-quick-cancel {
		height: 25px;
		border: 0;
		border-radius: 6px;
		background: transparent;
		color: var(--text-secondary);
		font: inherit;
		font-size: 11.5px;
		cursor: pointer;
	}
	.cv-quick-cancel:hover {
		background: var(--bg-surface);
	}
</style>

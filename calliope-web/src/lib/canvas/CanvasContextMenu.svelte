<script lang="ts">
	/**
	 * Canvas context menu (right-click): pane (add workflow / 3D Stage / paste /
	 * auto-layout / fit), node (run / regenerate / duplicate / delete), edge
	 * (delete / rename link label) and multi-selection (duplicate / delete).
	 */
	import { t } from '$lib/i18n.svelte';
	import type { WorkflowOption } from '$lib/agentComposer';
	import { placeMenuAt } from './layout';

	export type ContextTarget =
		| { kind: 'pane'; x: number; y: number }
		| {
				kind: 'node';
				x: number;
				y: number;
				nodeId: number;
				nodeType: 'entity' | 'image' | 'video' | 'workflow' | 'stage';
				entityType?: string | null;
				status?: string;
				canRegenerate: boolean;
				canDuplicate: boolean;
		  }
		| { kind: 'edge'; x: number; y: number; edgeId: number; edgeKind: 'data' | 'link'; label: string }
		| { kind: 'selection'; x: number; y: number; count: number };

	interface Props {
		menu: ContextTarget | null;
		viewport: { w: number; h: number };
		workflows: WorkflowOption[];
		hasClipboard: boolean;
		onClose: () => void;
		onAddWorkflowAt: (workflowId: number, point: { x: number; y: number }) => void;
		onAddStageAt: (point: { x: number; y: number }) => void;
		onPaste: (point: { x: number; y: number }) => void;
		onTidy: () => void;
		onFit: () => void;
		onRunNode: (nodeId: number) => void;
		onRegenerateNode: (nodeId: number) => void;
		onDuplicateNode: (nodeId: number) => void;
		onDeleteNode: (nodeId: number) => void;
		onDuplicateSelection: () => void;
		onDeleteSelection: () => void;
		onDeleteEdge: (edgeId: number) => void;
		onRenameLink: (edgeId: number, label: string) => void;
	}

	let {
		menu,
		viewport,
		workflows,
		hasClipboard,
		onClose,
		onAddWorkflowAt,
		onAddStageAt,
		onPaste,
		onTidy,
		onFit,
		onRunNode,
		onRegenerateNode,
		onDuplicateNode,
		onDeleteNode,
		onDuplicateSelection,
		onDeleteSelection,
		onDeleteEdge,
		onRenameLink,
	}: Props = $props();

	let el: HTMLDivElement | undefined = $state();
	let wfSearch = $state('');
	let linkDraft = $state('');
	let renamingEdge = $state<number | null>(null);

	$effect(() => {
		const current = menu;
		if (!current) return;
		wfSearch = '';
		linkDraft = current.kind === 'edge' && current.edgeKind === 'link' ? current.label : '';
		renamingEdge = null;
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

	const filteredWorkflows = $derived(
		workflows.filter((w) => !wfSearch.trim() || w.name.toLowerCase().includes(wfSearch.trim().toLowerCase())),
	);
	const estimated = $derived(
		menu?.kind === 'pane' ? { w: 260, h: 360 } : menu?.kind === 'edge' ? { w: 230, h: 150 } : { w: 200, h: 190 },
	);
	const pos = $derived(menu ? placeMenuAt({ x: menu.x, y: menu.y }, estimated, viewport) : null);
</script>

{#if menu && pos}
	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<div
		bind:this={el}
		class="cv-menu"
		style={`left:${pos.x}px;top:${pos.y}px`}
		role="menu"
		tabindex="-1"
		data-testid="canvas-context-menu"
		oncontextmenu={(e) => e.preventDefault()}
	>
		{#if menu.kind === 'pane'}
			<div class="cv-menu-title">{t('canvas.menu.addNode')}</div>
			<input class="cv-menu-search" placeholder={t('canvas.menu.searchWorkflows')} bind:value={wfSearch} data-testid="context-wf-search" />
			<div class="cv-menu-scroll">
				{#each filteredWorkflows.slice(0, 8) as wf (wf.id)}
					<button type="button" role="menuitem" onclick={() => onAddWorkflowAt(wf.id, { x: menu.x, y: menu.y })}>
						{wf.name}
					</button>
				{:else}
					<span class="cv-menu-empty">{t('canvas.menu.noWorkflows')}</span>
				{/each}
			</div>
			<button type="button" role="menuitem" data-testid="context-add-stage" onclick={() => onAddStageAt({ x: menu.x, y: menu.y })}>
				{t('canvas.addStage')}
			</button>
			<div class="cv-menu-sep"></div>
			<button type="button" role="menuitem" disabled={!hasClipboard} onclick={() => onPaste({ x: menu.x, y: menu.y })}>
				{t('canvas.menu.paste')}
			</button>
			<button type="button" role="menuitem" onclick={onTidy}>{t('canvas.menu.autoLayout')}</button>
			<button type="button" role="menuitem" onclick={onFit}>{t('canvas.fitView')}</button>
		{:else if menu.kind === 'node'}
			<div class="cv-menu-title">
				{menu.nodeType === 'workflow' ? t('canvas.runNode') : menu.entityType ?? menu.nodeType}
			</div>
			{#if menu.nodeType === 'workflow'}
				<button type="button" role="menuitem" onclick={() => onRunNode(menu.nodeId)}>{t('canvas.runNode')}</button>
			{/if}
			{#if menu.canRegenerate}
				<button type="button" role="menuitem" onclick={() => onRegenerateNode(menu.nodeId)}>{t('canvas.regenerate')}</button>
			{/if}
			{#if menu.canDuplicate}
				<button type="button" role="menuitem" onclick={() => onDuplicateNode(menu.nodeId)}>{t('canvas.duplicateNode')}</button>
				<button type="button" role="menuitem" class="danger" onclick={() => onDeleteNode(menu.nodeId)}>{t('canvas.deleteNode')}</button>
			{/if}
			{#if menu.nodeType === 'entity'}
				<span class="cv-menu-note">{t('canvas.menu.entityVeto')}</span>
			{/if}
		{:else if menu.kind === 'edge'}
			<div class="cv-menu-title">{menu.edgeKind === 'link' ? t('canvas.edgeLinkLabel') : t('canvas.edgeDataRole')}</div>
			{#if menu.edgeKind === 'link'}
				{#if renamingEdge === menu.edgeId}
					<input
						class="cv-menu-search"
						value={linkDraft}
						maxlength="80"
						oninput={(e) => (linkDraft = e.currentTarget.value)}
						onkeydown={(e) => {
							if (e.key === 'Enter' && linkDraft.trim()) {
								onRenameLink(menu.edgeId, linkDraft.trim());
								onClose();
							}
						}}
					/>
					<button
						type="button"
						role="menuitem"
						disabled={!linkDraft.trim()}
						onclick={() => {
							onRenameLink(menu.edgeId, linkDraft.trim());
							onClose();
						}}>{t('canvas.menu.rename')}</button
					>
				{:else}
					<button type="button" role="menuitem" onclick={() => (renamingEdge = menu.edgeId)}>
						{t('canvas.menu.renameLink', { label: menu.label })}
					</button>
				{/if}
			{/if}
			<button type="button" role="menuitem" class="danger" onclick={() => onDeleteEdge(menu.edgeId)}>{t('canvas.deleteEdge')}</button>
		{:else if menu.kind === 'selection'}
			<div class="cv-menu-title">{t('canvas.selectedCount', { n: menu.count })}</div>
			<button type="button" role="menuitem" onclick={onDuplicateSelection}>{t('canvas.duplicateSelected')}</button>
			<button type="button" role="menuitem" class="danger" onclick={onDeleteSelection}>{t('canvas.deleteSelected')}</button>
		{/if}
	</div>
{/if}

<style>
	.cv-menu {
		position: fixed;
		z-index: 60;
		min-width: 200px;
		max-width: 280px;
		display: flex;
		flex-direction: column;
		gap: 1px;
		padding: 5px;
		background: var(--bg-elevated);
		border: 1px solid var(--border);
		border-radius: 10px;
		box-shadow: 0 16px 44px rgba(0, 0, 0, 0.5);
		font-size: 12.5px;
		color: var(--text-primary);
	}
	.cv-menu-title {
		padding: 4px 8px 2px;
		font-size: 10.5px;
		font-weight: 600;
		letter-spacing: 0.04em;
		text-transform: uppercase;
		color: var(--text-muted);
	}
	.cv-menu-search {
		margin: 2px 4px 4px;
		height: 26px;
		padding: 0 7px;
		border: 1px solid var(--border);
		border-radius: 7px;
		background: var(--bg-surface);
		color: var(--text-primary);
		font: inherit;
		font-size: 12px;
		outline: none;
	}
	.cv-menu-search:focus {
		border-color: var(--accent);
	}
	.cv-menu-scroll {
		max-height: 140px;
		overflow-y: auto;
		display: flex;
		flex-direction: column;
	}
	.cv-menu button {
		height: 27px;
		padding: 0 8px;
		border: 0;
		border-radius: 6px;
		background: transparent;
		color: var(--text-primary);
		font: inherit;
		text-align: left;
		cursor: pointer;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.cv-menu button:hover:not(:disabled) {
		background: var(--bg-surface);
	}
	.cv-menu button:disabled {
		opacity: 0.4;
		cursor: default;
	}
	.cv-menu button.danger:hover {
		color: #e5697a;
	}
	.cv-menu-sep {
		height: 1px;
		margin: 3px 4px;
		background: var(--border);
	}
	.cv-menu-empty,
	.cv-menu-note {
		padding: 4px 8px;
		font-size: 11px;
		color: var(--text-muted);
	}
</style>

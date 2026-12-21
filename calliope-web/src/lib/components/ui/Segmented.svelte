<script lang="ts" generics="T extends string | number">
	/** A pill row of mutually exclusive options (`aria-pressed` toggle buttons). */
	interface Option<U> {
		value: U;
		label: string;
		title?: string;
		disabled?: boolean;
	}

	interface Props {
		options: ReadonlyArray<Option<T>>;
		value: T;
		/** Accessible name for the group. */
		label?: string;
		size?: 'sm' | 'md';
		class?: string;
		onchange?: (value: T) => void;
	}

	let {
		options,
		value,
		label,
		size = 'sm',
		class: className = '',
		onchange,
	}: Props = $props();

	function select(option: Option<T>) {
		if (option.disabled || option.value === value) return;
		value = option.value;
		onchange?.(option.value);
	}
</script>

<div class="segmented segmented-{size} {className}" role="group" aria-label={label}>
	{#each options as option (String(option.value))}
		<button
			type="button"
			class="seg"
			class:active={option.value === value}
			aria-pressed={option.value === value}
			disabled={option.disabled}
			title={option.title}
			onclick={() => select(option)}
		>
			{option.label}
		</button>
	{/each}
</div>

<style>
	.segmented {
		display: inline-flex;
		gap: 2px;
		padding: 2px;
		border: 1px solid var(--border);
		border-radius: 9999px;
		background: var(--bg-elevated);
	}
	.seg {
		border: none;
		background: transparent;
		color: var(--text-secondary);
		font-family: inherit;
		font-weight: 600;
		white-space: nowrap;
		cursor: pointer;
		border-radius: 9999px;
		transition:
			background-color 120ms ease,
			color 120ms ease;
	}
	.segmented-sm .seg {
		min-height: 24px;
		padding: 2px 10px;
		font-size: 12px;
	}
	.segmented-md .seg {
		min-height: 30px;
		padding: 4px 14px;
		font-size: 13px;
	}
	.seg:hover:not(:disabled):not(.active) {
		color: var(--text-primary);
		background: rgba(255, 255, 255, 0.05);
	}
	.seg.active {
		background: var(--bg-surface);
		color: var(--text-primary);
		box-shadow: 0 0 0 1px var(--accent);
	}
	.seg:disabled {
		opacity: 0.4;
		cursor: not-allowed;
	}
	.seg:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 1px;
	}
</style>

<script lang="ts">
	/**
	 * Range slider with a filled track. `oninput` fires while dragging (live
	 * preview), `onchange` fires once on release (where an undo entry belongs).
	 */
	interface Props {
		value: number;
		min?: number;
		max?: number;
		step?: number | 'any';
		disabled?: boolean;
		/** Accessible name — sliders here have no visible label of their own. */
		label?: string;
		class?: string;
		oninput?: (value: number) => void;
		onchange?: (value: number) => void;
	}

	let {
		value = $bindable(0),
		min = 0,
		max = 100,
		step = 1,
		disabled = false,
		label,
		class: className = '',
		oninput,
		onchange,
	}: Props = $props();

	const percent = $derived(max > min ? ((value - min) / (max - min)) * 100 : 0);
</script>

<input
	type="range"
	class="slider {className}"
	class:disabled
	{min}
	{max}
	{step}
	{disabled}
	aria-label={label}
	style:--pct="{Math.min(100, Math.max(0, percent))}%"
	bind:value
	oninput={(event) => oninput?.(Number(event.currentTarget.value))}
	onchange={(event) => onchange?.(Number(event.currentTarget.value))}
/>

<style>
	.slider {
		--pct: 0%;
		--track: var(--border);
		--fill: var(--accent);
		--thumb: #fff;
		appearance: none;
		width: 100%;
		height: 18px;
		margin: 0;
		background: transparent;
		cursor: pointer;
	}
	.slider::-webkit-slider-runnable-track {
		height: 4px;
		border-radius: 9999px;
		background: linear-gradient(
			to right,
			var(--fill) 0,
			var(--fill) var(--pct),
			var(--track) var(--pct),
			var(--track) 100%
		);
	}
	.slider::-moz-range-track {
		height: 4px;
		border-radius: 9999px;
		background: linear-gradient(
			to right,
			var(--fill) 0,
			var(--fill) var(--pct),
			var(--track) var(--pct),
			var(--track) 100%
		);
	}
	.slider::-webkit-slider-thumb {
		appearance: none;
		width: 14px;
		height: 14px;
		margin-top: -5px;
		border-radius: 50%;
		background: var(--thumb);
		border: none;
		box-shadow: 0 1px 4px rgb(0 0 0 / 40%);
		transition: transform 100ms ease;
	}
	.slider::-moz-range-thumb {
		width: 14px;
		height: 14px;
		border-radius: 50%;
		background: var(--thumb);
		border: none;
		box-shadow: 0 1px 4px rgb(0 0 0 / 40%);
	}
	.slider:hover:not(.disabled)::-webkit-slider-thumb {
		transform: scale(1.15);
	}
	.slider:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 4px;
		border-radius: 9999px;
	}
	.slider.disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}
</style>

# Universal Waveform Engine — Claude Code implementation brief

Status: proposed software work, not implemented or hardware-qualified.

## Mission
Extend RedPitayaCore-MCP as the shared scientific instrument layer for PRISM and AURA. Preserve existing APIs, deterministic mock default, explicit operator gates and existing fixed-registry live TX boundary. Audit README, SECURITY, PROTOCOL, current tools and tests before changes. Do not activate hardware or broaden live TX permissions in this workstream.

## P0 — Audit
Inventory existing waveform, acquisition, backend and MCP tools; establish regression baseline and identify reusable components. Distinguish baseband DAC/AWG from SDR IQ transport; do not assume either backend supports the other.

## P1 — Offline waveform engine
Implement typed waveform specifications and deterministic offline synthesis for sine, square, triangle, sawtooth, DC, PWM, single/unipolar/bipolar pulse, pulse train, Gaussian pulse, configurable rise/fall, multisine, linear/log chirp, stepped sweep, PRBS, white/coloured noise, arbitrary samples, composite waveforms and sequences. Model continuous, finite and burst modes as capabilities, not guaranteed hardware support.

## P2 — Multisine
Independent tone frequency/amplitude/phase, linear/log/custom grids, coherent FFT-bin alignment, requested versus achievable frequency reporting, Schroeder phase initialization, numerical crest-factor optimization, peak/RMS normalization, per-tone allocation, reproducible seeds and leakage diagnostics. Initial PRISM target 100 Hz–100 kHz subject to actual capability. Never silently round or rescale.

## P3 — Preview and validation
Report time samples, spectrum, peak, RMS, peak-to-peak, crest factor, DC, bandwidth, duration, sample count/rate, resolution, clipping and capability compatibility. Reject invalid inputs. Document units and distinguish digital full scale from volts. Bound resource use.

## P4 — Backend contracts
Design mock and capability-aware SCPI/native AWG interfaces; assess standard buffer, trigger and burst constraints. Document advanced FPGA/DMA/streaming integration with RedPitayaFPGA-MCP as a separate gated commissioning task. Keep arbitrary samples and new waveform types offline only until separately reviewed and qualified. Do not weaken existing live TX allowlists, band limits or acknowledgements.

## P5 — Acquisition
Reuse synchronous dual-channel capture where available; specify trigger, pre/post windows, timestamps, actual sample rate, channel calibration, clipping and uncertainty metadata. Configurable current reference and sensor channels. Mock and recorded replay first; hardware timing unverified until commissioning.

## P6 — Generic analysis
FFT/PSD, complex amplitude and phase, coherent demodulation, transfer function and cross spectra, SNR, harmonic/intermodulation diagnostics, leakage, background subtraction, transient extraction and uncertainty. Use measured excitation reference, not commanded voltage. MPT-specific physics and AI measurement policy remain in PRISM.

## P7 — MCP interface
Audit and reuse existing names; propose get_waveform_capabilities, preview_waveform, validate_waveform, analyse_waveform, optimise_crest_factor, offline waveform synthesis (pulse/multisine/chirp/noise/arbitrary), capture_synchronised, measure_transfer_function, generation status and stop contracts. Document JSON schemas, units, errors and backend capabilities. Offline synthesis must never implicitly transmit.

## P8 — Application integration
PRISM: stepped sine, pulse TD-MPT, multisine, chirp and adaptive waveform candidate evaluation. AURA: preserve existing fingerprinting workflows and reproducible metadata. Keep AI policy external to Core. Add cross-repository mock contract tests.

## P9 — Simulation and validation
Mock linear transfer functions, noise, gain/phase errors, timing offsets, quantisation, clipping and bandwidth. Analytical tests for frequency/amplitude/phase, crest factor, chirp and pulse timing. Negative tests, regression tests, schema validation and integration tests. No fabricated physical results.

## P10 — Delivery
Implement working offline modules, not scaffolding. Document APIs, examples, architecture, CI and commissioning gates. Commit logically separated phases and push; verify CI and fix regressions. Report commit hashes, test counts, benchmark results, unsupported capabilities and hardware-dependent acceptance criteria. Do not activate hardware. Preserve current live fixed-registry TX boundary; any expansion requires separate explicit review and commissioning.

## Definition of done
Offline waveform families, multisine optimisation, validation, mock acquisition and analysis, MCP contracts, PRISM/AURA mock compatibility, tests and documentation complete. Hardware-dependent features clearly marked unverified. Existing live behavior unchanged.

"""Universal decomposition, Specs 011-013 (docs/research/universal-decomposition.md, sections 13-15).

Standalone MIT library, numpy and scipy only, no Blender, no GPU:
  synth      synthetic surfaces, noise, occlusion, outliers, silhouette rays
  cases      the G / B cases of section 10 with fixed seeds
  noise      noise model: kappa and sigma_n calibration, Poisson-disk thinning, per-source bias and confidence
  kinematic  Plucker scatter-matrix classifier with top-k card families
  profile    revolve profile r(z) split into line / arc / cubic segments by description length
  ngon       facet merge, harmonic (N, theta0) estimate, robust IRLS with one-sided silhouette rays
  models, fit, views, mdl    family models, per-family fits, multi-view evidence, the MDL selector (Spec 012)
  group, card                arrays, coaxial and codirectional grouping, patches to parts, card.json (Spec 012/013)
  segment    stage 2 segmentation without a learned segmenter: surface patches, tubes, clusters (Spec 013)
  coplanar   parent plane / axis locked to an array of repeated children, kept by MDL (Spec 013)
  repair     residual-driven repair tree with relative-gain stopping (Spec 013)
  pipeline   raw cloud -> segment -> parts -> arrays -> MDL -> lock -> repair -> validated card (Spec 013)
Not wired into the skills yet: nothing under .claude/skills imports it (the Blender builder is Spec 014).
"""

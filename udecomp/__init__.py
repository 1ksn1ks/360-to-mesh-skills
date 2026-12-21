"""Universal decomposition, Spec 011 steps 1-3 (docs/research/universal-decomposition.md, section 13).

Standalone MIT library, numpy and scipy only, no Blender, no GPU:
  synth      synthetic surfaces, noise, occlusion, outliers, silhouette rays
  cases      the G / B cases of section 10 with fixed seeds
  noise      noise model: kappa and sigma_n calibration, Poisson-disk thinning, per-source bias and confidence
  kinematic  Plucker scatter-matrix classifier with top-k card families
  profile    revolve profile r(z) split into line / arc / cubic segments by description length
  ngon       facet merge, harmonic (N, theta0) estimate, robust IRLS with one-sided silhouette rays
Not part of the pipeline yet: nothing under .claude/skills imports it.
"""

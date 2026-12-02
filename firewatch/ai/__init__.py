"""AI surrogate of the CA ensemble (requires PyTorch: ``pip install -r requirements-ai.txt``).

The CA engine is the *teacher*: it is slow-ish but interpretable and rule-based.
A U-Net *student* learns to predict the ensemble's burn-probability map
straight from the floor plan, sprinkler layout and ignition point, in one
forward pass. The same pattern is used by learned weather models (trained on
numerical simulations) and by recent CA-trained wildfire surrogates.

``features`` and ``dataset`` need only numpy. ``model``, ``train`` and
``surrogate`` need torch.
"""

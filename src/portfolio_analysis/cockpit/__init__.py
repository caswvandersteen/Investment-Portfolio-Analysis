"""The private cockpit (D41 phase 1, D42): a local Streamlit app on the outputs of the `portfolio` commands.

It reads, it never computes or writes: `data` finds and loads the outputs
with where they came from, `charts` turns them into Plotly figures (shared
with the public site of phase 2), and `app` with `pages/` lays them out.
Start it with `portfolio cockpit`; it listens on localhost only.
"""

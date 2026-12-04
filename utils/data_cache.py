"""Bounded, session-local reuse for the app's read-only data snapshots.

Only loader-versioned frames are cached. Ad-hoc frames remain uncached so callers
can edit test/development data between runs. Each key retains just its last result.
"""
import streamlit as st


VIEW_PREFIX = "_data_view_"


def session_result(key, frames, parameters, compute):
    """Reuse a result while the exact source frames and options are unchanged.

    Inputs and results are read-only by convention. Functions that edit a frame
    must first select/copy their working columns. Nothing is shared across users.
    """
    if not all(frame.attrs.get("_source_version") for frame in frames):
        return compute()
    state_key = f"{VIEW_PREFIX}{key}"
    cached = st.session_state.get(state_key)
    if (
        cached is not None
        and cached[1] == parameters
        and len(cached[0]) == len(frames)
        and all(old is new for old, new in zip(cached[0], frames))
    ):
        return cached[2]
    result = compute()
    st.session_state[state_key] = (frames, parameters, result)
    return result

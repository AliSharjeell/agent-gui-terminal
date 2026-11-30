"""Unit tests for Hyprland-style master-stack and grid tiling geometry."""

from __future__ import annotations

from agent_gui_terminal.window_mgr import compute_tile_rects


def test_single_window_respects_topbar_dock_and_gaps():
    rects = compute_tile_rects(1, 1280, 800, top_margin=32, bottom_margin=68, gap=10)
    assert rects == [(10, 32, 1260, 700)]


def test_two_windows_split_evenly_with_gap():
    rects = compute_tile_rects(2, 1280, 800, top_margin=32, bottom_margin=68, gap=10)
    assert len(rects) == 2
    (x1, y1, w1, h1), (x2, y2, w2, h2) = rects
    assert y1 == y2 == 32
    assert h1 == h2 == 700
    assert x1 + w1 + 10 == x2
    assert x2 + w2 == 1270


def test_three_windows_use_hyprland_master_stack():
    rects = compute_tile_rects(3, 1280, 800, top_margin=32, bottom_margin=68, gap=10)
    assert len(rects) == 3
    master, top_right, bot_right = rects
    assert master[3] == 700  # full usable height
    assert top_right[0] == bot_right[0] == master[0] + master[2] + 10
    assert top_right[1] + top_right[3] + 10 == bot_right[1]
    assert bot_right[1] + bot_right[3] == 732


def test_four_windows_create_2x2_grid():
    rects = compute_tile_rects(4, 1280, 800, top_margin=32, bottom_margin=68, gap=10)
    assert len(rects) == 4
    # No overlap between cell (0,0) and cell (1,1)
    assert rects[0][0] + rects[0][2] < rects[3][0]
    assert rects[0][1] + rects[0][3] < rects[3][1]

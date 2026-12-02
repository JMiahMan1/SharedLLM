package com.jarvisos.app.widgets;

/** Chooses the single-game widget's layout from its launcher-reported size. */
final class GameWidgetFit {
    /** Android's usual dp width and height for a two-cell widget. */
    static final int TWO_CELLS_DP = 110;

    enum Layout {
        COMPACT,
        FULL
    }

    private GameWidgetFit() {}

    static boolean compact(int widthDp, int heightDp) {
        return layoutForSize(widthDp, heightDp) == Layout.COMPACT;
    }

    /** The icon layout is for 1x1 only; narrow or short multi-cell widgets keep the full layout. */
    static Layout layoutForSize(int widthDp, int heightDp) {
        if (widthDp <= 0 || heightDp <= 0) return Layout.FULL;
        return widthDp < TWO_CELLS_DP && heightDp < TWO_CELLS_DP
            ? Layout.COMPACT : Layout.FULL;
    }
}

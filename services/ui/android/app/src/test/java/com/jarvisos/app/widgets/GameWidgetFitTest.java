package com.jarvisos.app.widgets;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class GameWidgetFitTest {
    @Test
    public void oneCellUsesTheCompactIconAndLabel() {
        assertTrue(GameWidgetFit.compact(82, 96));
        assertTrue(GameWidgetFit.compact(50, 50));
    }

    @Test
    public void twoCellsKeepTheFullCard() {
        assertFalse(GameWidgetFit.compact(110, 110));
        assertFalse(GameWidgetFit.compact(180, 140));
    }

    @Test
    public void missingLauncherDimensionsUseTheFullCard() {
        assertFalse(GameWidgetFit.compact(0, 0));
    }
}

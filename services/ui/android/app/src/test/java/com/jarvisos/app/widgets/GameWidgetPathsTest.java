package com.jarvisos.app.widgets;

import static org.junit.Assert.assertEquals;

import org.junit.Test;

/** Desktop-JVM tests for the single-game widget's tap target. */
public class GameWidgetPathsTest {

    @Test
    public void opensTheConfiguredGame() {
        assertEquals("/family?tab=games&play=family-cloud-hop",
            GameWidgetPaths.path("family-cloud-hop"));
    }

    @Test
    public void escapesASlugWithSpaces() {
        assertEquals("/family?tab=games&play=my%20game", GameWidgetPaths.path("my game"));
    }

    @Test
    public void fallsBackToTheShelfBeforeAGameIsChosen() {
        assertEquals("/family?tab=games", GameWidgetPaths.path(""));
        assertEquals("/family?tab=games", GameWidgetPaths.path(null));
    }
}

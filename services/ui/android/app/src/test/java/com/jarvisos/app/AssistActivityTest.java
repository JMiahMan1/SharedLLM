package com.jarvisos.app;

import static org.junit.Assert.assertEquals;

import android.content.Intent;
import org.junit.Test;

/** The assistant trigger opens the existing assistant screen, wherever it comes from. */
public class AssistActivityTest {

    @Test
    public void askJarvisCarriesTheDeepLinkAndReusesTheAppTask() {
        AssistActivity.askJarvisValues((action, data, flags, extraKey, extraValue) -> {
            assertEquals(Intent.ACTION_VIEW, action);
            assertEquals(DeepLink.OPEN_URI_PREFIX + AssistActivity.ASSIST_PATH, data);
            assertEquals(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP
                    | Intent.FLAG_ACTIVITY_CLEAR_TOP, flags);
            assertEquals(PushNotifier.EXTRA_OPEN_PATH, extraKey);
            assertEquals(AssistActivity.ASSIST_PATH, extraValue);
        });
    }
}

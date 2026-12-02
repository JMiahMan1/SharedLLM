package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import java.io.File;
import javax.xml.parsers.DocumentBuilderFactory;
import org.junit.Test;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.NodeList;

/**
 * A game goes on the home screen one way: the badged "Jarvis game" shortcut.
 * The two older single-game widgets stay installed for phones that already
 * placed one, but must no longer appear in the launcher's widget list.
 */
public class GameWidgetProviderTest {

    private static final String ANDROID = "http://schemas.android.com/apk/res/android";

    @Test
    public void bothGameWidgetsAreHiddenFromTheWidgetPicker() throws Exception {
        assertHidden(".widgets.GameWidget", "@xml/game_widget_info");
        assertHidden(".widgets.GameIconWidget", "@xml/game_icon_widget_info");
    }

    @Test
    public void theJarvisGamePickerIsStillAShortcut() throws Exception {
        Element picker = activity(".GameShortcutPickerActivity");
        assertNotNull("the Jarvis game shortcut picker must stay declared", picker);
        assertEquals("Jarvis game", picker.getAttributeNS(ANDROID, "label"));

        boolean createsShortcut = false;
        NodeList actions = picker.getElementsByTagName("action");
        for (int i = 0; i < actions.getLength(); i++) {
            if ("android.intent.action.CREATE_SHORTCUT"
                    .equals(((Element) actions.item(i)).getAttributeNS(ANDROID, "name"))) {
                createsShortcut = true;
            }
        }
        assertTrue(".GameShortcutPickerActivity must answer CREATE_SHORTCUT", createsShortcut);
    }

    private static void assertHidden(String provider, String expectedInfo) throws Exception {
        Element receiver = receiver(provider);
        assertNotNull("no widget provider for " + provider, receiver);

        String info = null;
        NodeList metas = receiver.getElementsByTagName("meta-data");
        for (int i = 0; i < metas.getLength(); i++) {
            Element meta = (Element) metas.item(i);
            if ("android.appwidget.provider".equals(meta.getAttributeNS(ANDROID, "name"))) {
                info = meta.getAttributeNS(ANDROID, "resource");
            }
        }
        assertEquals(expectedInfo, info);

        String resource = info.substring("@xml/".length());
        File infoFile = new File(appDir(), "src/main/res/xml/" + resource + ".xml");
        assertTrue(infoFile.getPath(), infoFile.isFile());
        Element root = parse(infoFile).getDocumentElement();
        assertEquals("appwidget-provider", root.getTagName());
        String features = root.getAttributeNS(ANDROID, "widgetFeatures");
        assertTrue(provider + " must carry hide_from_picker, was " + features,
                (" " + features + " ").contains(" hide_from_picker "));
    }

    private static Element receiver(String name) throws Exception {
        return elementWithName("receiver", name);
    }

    private static Element activity(String name) throws Exception {
        return elementWithName("activity", name);
    }

    private static Element elementWithName(String tag, String name) throws Exception {
        NodeList nodes = manifest().getElementsByTagName(tag);
        for (int i = 0; i < nodes.getLength(); i++) {
            Element element = (Element) nodes.item(i);
            if (name.equals(element.getAttributeNS(ANDROID, "name"))) return element;
        }
        return null;
    }

    private static Document manifest() throws Exception {
        return parse(new File(appDir(), "src/main/AndroidManifest.xml"));
    }

    private static Document parse(File file) throws Exception {
        DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
        factory.setNamespaceAware(true);
        return factory.newDocumentBuilder().parse(file);
    }

    /** The app module, whether Gradle ran the test from the module or the repo root. */
    private static File appDir() {
        File dir = new File(System.getProperty("user.dir"));
        for (int i = 0; i < 6 && dir != null; i++, dir = dir.getParentFile()) {
            if (new File(dir, "src/main/AndroidManifest.xml").isFile()) return dir;
            if (new File(dir, "app/src/main/AndroidManifest.xml").isFile()) {
                return new File(dir, "app");
            }
        }
        fail("could not find the Android app module from " + System.getProperty("user.dir"));
        return null;
    }
}

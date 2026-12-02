package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.List;
import javax.xml.parsers.DocumentBuilderFactory;
import org.junit.Test;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.NodeList;

/**
 * The manifest is the launcher's list of apps: every activity-alias it declares
 * must have a route in AppSections and a real adaptive icon, or Android shows an
 * entry that opens nothing.
 */
public class AppSectionManifestTest {

    private static final String ANDROID = "http://schemas.android.com/apk/res/android";

    @Test
    public void everyDeclaredAliasMapsToARoute() throws Exception {
        List<Element> aliases = aliases();
        assertEquals("one alias per section", AppSections.ALL.size(), aliases.size());
        for (Element alias : aliases) {
            String name = alias.getAttributeNS(ANDROID, "name");
            AppSections.Section section = sectionForAlias(name);
            assertNotNull("no AppSections entry for " + name, section);
            assertEquals(section.route, AppSections.routeForComponent(qualified(name)));
            assertEquals(".MainActivity", alias.getAttributeNS(ANDROID, "targetActivity"));
            assertEquals("true", alias.getAttributeNS(ANDROID, "exported"));
        }
    }

    @Test
    public void everyAliasIsALauncherEntryWithItsOwnIconAndLabel() throws Exception {
        for (Element alias : aliases()) {
            String name = alias.getAttributeNS(ANDROID, "name");
            AppSections.Section section = sectionForAlias(name);
            assertNotNull("no AppSections entry for " + name, section);
            assertEquals(section.aliasName().substring("com.jarvisos.app".length()), name);

            assertEquals(section.label, alias.getAttributeNS(ANDROID, "label"));
            String icon = "@mipmap/" + section.iconName();
            assertEquals(icon, alias.getAttributeNS(ANDROID, "icon"));
            assertEquals(icon, alias.getAttributeNS(ANDROID, "roundIcon"));

            List<String> actions = new ArrayList<>();
            NodeList filters = alias.getElementsByTagName("intent-filter");
            assertEquals(1, filters.getLength());
            NodeList nodes = alias.getElementsByTagName("action");
            for (int i = 0; i < nodes.getLength(); i++) {
                actions.add(((Element) nodes.item(i)).getAttributeNS(ANDROID, "name"));
            }
            List<String> categories = new ArrayList<>();
            NodeList cats = alias.getElementsByTagName("category");
            for (int i = 0; i < cats.getLength(); i++) {
                categories.add(((Element) cats.item(i)).getAttributeNS(ANDROID, "name"));
            }
            assertTrue(name, actions.contains("android.intent.action.MAIN"));
            assertTrue(name, categories.contains("android.intent.category.LAUNCHER"));
        }
    }

    @Test
    public void theDefaultDrawerSetMatchesTheManifest() throws Exception {
        for (Element alias : aliases()) {
            AppSections.Section section = sectionForAlias(alias.getAttributeNS(ANDROID, "name"));
            assertNotNull(section);
            String enabled = alias.getAttributeNS(ANDROID, "enabled");
            assertEquals(section.id, section.defaultEnabled ? "true" : "false", enabled);
        }
    }

    @Test
    public void everyAliasHasAnAdaptiveIconAndForegroundGlyph() throws Exception {
        File app = appDir();
        String colors = read(new File(app, "src/main/res/values/colors.xml"));
        for (Element alias : aliases()) {
            AppSections.Section section = sectionForAlias(alias.getAttributeNS(ANDROID, "name"));
            assertNotNull(section);
            String id = section.id;

            File icon = new File(app, "src/main/res/mipmap-anydpi-v26/" + section.iconName() + ".xml");
            assertTrue(icon.getPath(), icon.isFile());
            String xml = read(icon);
            assertTrue(id, xml.contains("@color/ic_section_" + id + "_background"));
            assertTrue(id, xml.contains("@drawable/ic_section_" + id + "_foreground"));
            assertTrue("themed icon layer for Android 13", xml.contains("<monochrome"));

            File foreground = new File(app,
                    "src/main/res/drawable/ic_section_" + id + "_foreground.xml");
            assertTrue(foreground.getPath(), foreground.isFile());
            assertTrue("white Material glyph", read(foreground).contains("@drawable/"));

            assertTrue("missing background colour for " + id,
                    colors.contains("name=\"ic_section_" + id + "_background\""));
        }
    }

    private static List<Element> aliases() throws Exception {
        File manifest = new File(appDir(), "src/main/AndroidManifest.xml");
        DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
        factory.setNamespaceAware(true);
        Document doc = factory.newDocumentBuilder().parse(manifest);
        List<Element> out = new ArrayList<>();
        NodeList nodes = doc.getElementsByTagName("activity-alias");
        for (int i = 0; i < nodes.getLength(); i++) {
            Element alias = (Element) nodes.item(i);
            if (alias.getAttributeNS(ANDROID, "name").startsWith(".AppIcon")) out.add(alias);
        }
        return out;
    }

    private static AppSections.Section sectionForAlias(String name) {
        int dot = name.lastIndexOf('.');
        String shortName = dot < 0 ? name : name.substring(dot + 1);
        if (!shortName.startsWith("AppIcon")) return null;
        String id = shortName.substring("AppIcon".length()).toLowerCase(java.util.Locale.ROOT);
        return AppSections.byId(id);
    }

    private static String qualified(String name) {
        return name.startsWith(".") ? "com.jarvisos.app" + name : name;
    }

    private static String read(File file) throws Exception {
        return new String(Files.readAllBytes(file.toPath()), StandardCharsets.UTF_8);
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

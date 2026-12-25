package com.jarvis.familygames;

import java.net.URI;
import java.net.URISyntaxException;

/** Which page belongs into the app. No Android in here, so a plain unit test covers it. */
final class Address {
    private final String base;

    Address(String base) {
        this.base = base;
    }

    /** The page the app starts with: the remote's list on a TV, the phone page everywhere else. */
    String home(boolean tv) {
        return base + (tv ? "/tv-home" : "/games");
    }

    /** Only the games' own server, only encrypted: anything else opens in the browser. */
    boolean isOurs(String url) {
        URI there = parse(url);
        URI here = parse(base);
        return there != null && here != null && "https".equalsIgnoreCase(there.getScheme())
                && here.getHost().equalsIgnoreCase(there.getHost()) && here.getPort() == there.getPort()
                && there.getUserInfo() == null;
    }

    /** What a tapped link or scanned code opens; the start page for anything that is not ours. */
    String opened(String link, boolean tv) {
        return link != null && isOurs(link) ? link : home(tv);
    }

    /** The start page is on screen: Back leaves the app instead of going round in circles. */
    boolean isHome(String url, boolean tv) {
        URI there = parse(url);
        return there != null && isOurs(url) && home(tv).equals(base + there.getPath());
    }

    private static URI parse(String url) {
        try {
            URI uri = new URI(url);
            return uri.getHost() == null ? null : uri;
        } catch (URISyntaxException | NullPointerException e) {
            return null;
        }
    }
}

package com.jarvis.familygames;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class AddressTest {
    private final Address address = new Address("https://games.example.org");

    @Test
    public void aTvStartsWithTheListForTheRemoteAPhoneWithTheTouchPage() {
        assertEquals("https://games.example.org/tv-home", address.home(true));
        assertEquals("https://games.example.org/games", address.home(false));
    }

    @Test
    public void onlyTheGamesOwnServerIsShownInTheApp() {
        assertTrue(address.isOurs("https://games.example.org/play/x#room=RUTH"));
        assertTrue(address.isOurs("https://GAMES.example.org/games"));
        for (String other : new String[] {"http://games.example.org/games", "https://example.org/games",
                "https://games.example.org.evil.test/", "https://games.example.org@evil.test/",
                "https://someone@games.example.org/", "https://games.example.org:8443/", "javascript:alert(1)",
                "file:///data/x", "intent://x", "not a link", "", null}) {
            assertFalse(String.valueOf(other), address.isOurs(other));
        }
    }

    @Test
    public void anInvitationOpensItsGameAndAStrangeLinkOpensTheStartPage() {
        assertEquals("https://games.example.org/join/RUTH", address.opened("https://games.example.org/join/RUTH", false));
        assertEquals("https://games.example.org/games", address.opened("https://evil.test/join/RUTH", false));
        assertEquals("https://games.example.org/games", address.opened(null, false));
    }

    @Test
    public void backLeavesOnlyFromTheStartPage() {
        assertTrue(address.isHome("https://games.example.org/games", false));
        assertTrue(address.isHome("https://games.example.org/games?code=", false));
        assertFalse(address.isHome("https://games.example.org/play/family-checkers", false));
        assertFalse(address.isHome("https://games.example.org/games", true));
    }
}

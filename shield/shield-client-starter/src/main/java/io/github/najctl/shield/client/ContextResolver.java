package io.github.najctl.shield.client;

import jakarta.servlet.http.HttpServletRequest;
import io.github.najctl.shield.api.Shield.Context;

@FunctionalInterface
public interface ContextResolver {
    /** Derive identity and business facts from trusted application state. */
    Context resolve(HttpServletRequest request);

    /** Infrastructure checks may be excluded explicitly. Business requests are checked by default. */
    default boolean applies(HttpServletRequest request) { return true; }
}

package io.github.najctl.shield.engine;

import io.github.najctl.shield.api.Shield.*;

/** A trusted Spring bean, installed by the service owner. Names are CEL variables. */
public interface Plugin {
    String name();
    String type();
    Object read(Context context, Rule rule, int windowSeconds);
}

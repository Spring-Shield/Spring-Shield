package io.github.najctl.shield.engine;

import io.github.najctl.shield.api.Shield.*;
import java.util.*;

public final class Distribution {
    private Distribution() {}
    public static final String EXCHANGE = "shield.policy.changed.v1";
    public record Registration(String instance, Map<String,String> capabilities) {}
    public record Observation(Context context, Decision result) {}
    public record Snapshot(String service, List<Rule> rules) {}
}

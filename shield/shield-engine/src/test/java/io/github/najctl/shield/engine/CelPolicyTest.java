package io.github.najctl.shield.engine;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;
import static org.junit.jupiter.api.Assertions.*;

class CelPolicyTest {
    final ObjectMapper mapper=new ObjectMapper();
    CelPolicy parse(String expression,String countWhen,int window,Map<String,String> types){
        return CelPolicy.parse(mapper.valueToTree(Map.of("expression",expression,"countWhen",countWhen,
            "windowSeconds",window,"inputs",types)));
    }

    @Test void rejectsUnsafeOrInvalidExpressions(){
        var types=Map.of("confidential","bool");
        for(var expr:List.of("bad_name","confidential + 1","confidential &&","1","true","'confidential'",
            "confidential && true"+" ".repeat(512),"confidential && request_count > 0"))
            assertThrows(ResponseStatusException.class,()->parse(expr,"",0,types),expr);
        assertDoesNotThrow(()->parse("confidential","",0,types));
    }

    @Test void counterNeedsBoundedWindowAndIndependentGate(){
        var types=Map.of("request_count","int");
        for(int seconds:List.of(0,-1,86401))
            assertThrows(ResponseStatusException.class,()->parse("request_count > 1","true",seconds,types));
        assertThrows(ResponseStatusException.class,()->parse("request_count > 1","request_count > 0",5,types));
        assertThrows(ResponseStatusException.class,()->parse("request_count > 1","true",5,Map.of("request_count","bool")));
        assertDoesNotThrow(()->parse("request_count > 10","true",1,types));
    }
}

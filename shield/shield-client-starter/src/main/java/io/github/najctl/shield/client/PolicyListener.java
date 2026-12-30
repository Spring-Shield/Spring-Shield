package io.github.najctl.shield.client;

import io.github.najctl.shield.engine.Distribution;
import org.springframework.amqp.core.*;
import org.springframework.amqp.rabbit.connection.ConnectionFactory;
import org.springframework.amqp.rabbit.listener.SimpleMessageListenerContainer;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.*;

@Configuration(proxyBeanMethods=false)
@ConditionalOnProperty(name="spring-shield.rabbit.enabled",havingValue="true")
class PolicyListener {
    private final AnonymousQueue queue=new AnonymousQueue();

    @Bean Declarables shieldSubscriptions() {
        var exchange=new FanoutExchange(Distribution.EXCHANGE);
        return new Declarables(exchange,queue,BindingBuilder.bind(queue).to(exchange));
    }

    @Bean SimpleMessageListenerContainer policyRefreshListener(ConnectionFactory factory, ShieldClient client) {
        var listener=new SimpleMessageListenerContainer(factory);
        listener.setQueues(queue);
        listener.setMessageListener((MessageListener)ignored->client.refresh());
        return listener;
    }
}

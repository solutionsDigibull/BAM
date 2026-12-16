<#import "template.ftl" as layout>
<@layout.registrationLayout displayMessage=false; section>
<!-- template: info.ftl (BuLLM) -->
    <#if section = "header">
        <#if messageHeader??>
            ${kcSanitize(msg("${messageHeader}"))?no_esc}
        <#else>
            ${kcSanitize(message.summary)?no_esc}
        </#if>
    <#elseif section = "form">
        <div id="kc-info-message" class="bl-status bl-status-${(message.type!'info')}">
            <span class="bl-status-icon" aria-hidden="true"><#if (message.type!'info') = 'success'>&#10003;<#elseif (message.type!'info') = 'warning'>!<#elseif (message.type!'info') = 'error'>&#10005;<#else>i</#if></span>
            <div class="bl-status-body">
                <p class="instruction">${kcSanitize(message.summary)?no_esc}<#if requiredActions??><#list requiredActions>: <b><#items as reqActionItem>${kcSanitize(msg("requiredAction.${reqActionItem}"))?no_esc}<#sep>, </#items></b></#list></#if></p>
            </div>
        </div>
        <#if skipLink??>
        <#else>
            <div class="bl-actions">
                <#if pageRedirectUri?has_content>
                    <a class="bl-btn bl-btn-primary bl-btn-block" href="${pageRedirectUri}">${msg("bamContinueToBuLLM")}</a>
                <#elseif actionUri?has_content>
                    <a class="bl-btn bl-btn-primary bl-btn-block" href="${actionUri}">${msg("proceedWithAction")}</a>
                <#elseif (client.baseUrl)?has_content>
                    <a class="bl-btn bl-btn-primary bl-btn-block" href="${client.baseUrl}">${msg("bamContinueToBuLLM")}</a>
                </#if>
            </div>
        </#if>
    </#if>
</@layout.registrationLayout>

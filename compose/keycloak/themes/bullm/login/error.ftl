<#import "template.ftl" as layout>
<@layout.registrationLayout displayMessage=false; section>
<!-- template: error.ftl (BuLLM) -->
    <#if section = "header">
        ${kcSanitize(msg("errorTitle"))?no_esc}
    <#elseif section = "form">
        <div id="kc-error-message" class="bl-status bl-status-error">
            <span class="bl-status-icon" aria-hidden="true">&#10005;</span>
            <div class="bl-status-body">
                <p class="instruction">${kcSanitize(message.summary)?no_esc}</p>
                <p class="bl-hint">${msg("bamErrorHelp")}</p>
                <#if traceId??>
                    <p class="bl-hint" id="traceId">${msg("traceIdSupportMessage", traceId)}</p>
                </#if>
            </div>
        </div>
        <div class="bl-actions">
            <#if skipLink??>
            <#else>
                <#if client?? && client.baseUrl?has_content>
                    <a id="backToApplication" class="bl-btn bl-btn-primary bl-btn-block" href="${client.baseUrl}">${msg("bamBackToSignIn")}</a>
                </#if>
            </#if>
        </div>
    </#if>
</@layout.registrationLayout>

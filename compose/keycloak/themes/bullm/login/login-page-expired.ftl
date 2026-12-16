<#import "template.ftl" as layout>
<@layout.registrationLayout; section>
<!-- template: login-page-expired.ftl (BuLLM) -->
    <#if section = "header">
        ${msg("pageExpiredTitle")}
    <#elseif section = "form">
        <div class="bl-status bl-status-warning">
            <span class="bl-status-icon" aria-hidden="true">&#8987;</span>
            <div class="bl-status-body"><p id="instruction1" class="instruction">${msg("bamExpiredLead")}</p></div>
        </div>
        <div class="bl-actions">
            <a id="loginRestartLink" class="bl-btn bl-btn-primary bl-btn-block" href="${url.loginRestartFlowUrl}">${msg("bamExpiredRestart")}</a>
            <a id="loginContinueLink" class="bl-btn bl-btn-secondary bl-btn-block" href="${url.loginAction}">${msg("bamExpiredContinue")}</a>
        </div>
    </#if>
</@layout.registrationLayout>

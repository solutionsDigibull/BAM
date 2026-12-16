<#import "template.ftl" as layout>
<@layout.registrationLayout displayInfo=false; section>
<!-- template: select-authenticator.ftl (BuLLM) -->
    <#if section = "header" || section = "show-username">
        <#if section = "header">
            ${msg("loginChooseAuthenticator")}
        </#if>
    <#elseif section = "form">
        <p class="bl-lead">${msg("bamChooseLead")}</p>
        <ul class="bl-choice-list" role="list">
            <#list auth.authenticationSelections as authenticationSelection>
                <li>
                    <form id="kc-select-credential-form-${authenticationSelection?index}" class="bl-form" action="${url.loginAction}" method="post">
                        <input type="hidden" name="authenticationExecution" value="${authenticationSelection.authExecId}">
                        <button type="submit" class="bl-choice" id="kc-select-credential-${authenticationSelection?index}">
                            <span class="bl-choice-icon" aria-hidden="true"><i class="${properties['${authenticationSelection.iconCssClass}']!authenticationSelection.iconCssClass}"></i></span>
                            <span class="bl-choice-body">
                                <span class="bl-choice-title">${msg('${authenticationSelection.displayName}')}</span>
                                <span class="bl-choice-text">${msg('${authenticationSelection.helpText}')}</span>
                            </span>
                            <span class="bl-choice-arrow" aria-hidden="true">&rsaquo;</span>
                        </button>
                    </form>
                </li>
            </#list>
        </ul>
    </#if>
</@layout.registrationLayout>

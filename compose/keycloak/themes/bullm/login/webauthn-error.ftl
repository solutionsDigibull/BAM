<#import "template.ftl" as layout>
<#import "buttons.ftl" as buttons>
<@layout.registrationLayout ; section>
    <#if section = "header">
        ${msg("webauthn-error-title")}
    <#elseif section = "form">
        <div class="bl-status bl-status-error"><span class="bl-status-icon" aria-hidden="true">&#10005;</span><div class="bl-status-body"><p class="instruction">${kcSanitize(message.summary)?no_esc}</p><p class="bl-hint">${msg("bamWebauthnErrorHelp")}</p></div></div>

        <script type="text/javascript">
            <#outputformat "JavaScript">
            refreshPage = () => {
                document.getElementById('isSetRetry').value = 'retry';
                document.getElementById('executionValue').value = ${execution?c};
                document.getElementById('kc-error-credential-form').requestSubmit();
            }
            </#outputformat>
        </script>

        <form id="kc-error-credential-form" class="bl-form" action="${url.loginAction}"
              method="post">
            <input type="hidden" id="executionValue" name="authenticationExecution"/>
            <input type="hidden" id="isSetRetry" name="isSetRetry"/>

            <@buttons.actionGroup horizontal=true>
                <@buttons.button id="kc-try-again" name="try-again" label="doTryAgain" onclick="refreshPage()" />

                <#if isAppInitiatedAction??>
                    <form action="${url.loginAction}" class="bl-form" id="kc-webauthn-settings-form"
                          method="post">
                        <@buttons.button id="cancelWebAuthnAIA" name="cancel-aia" label="doCancel" type="secondary"/>
                    </form>
                </#if>
            </@buttons.actionGroup>
        </form>
    </#if>
</@layout.registrationLayout>
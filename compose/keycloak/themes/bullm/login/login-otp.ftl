<#import "template.ftl" as layout>
<#import "field.ftl" as field>
<#import "buttons.ftl" as buttons>
<@layout.registrationLayout displayMessage=!messagesPerField.existsError('totp'); section>
<!-- template: login-otp.ftl (BuLLM) -->
    <#if section="header">
        ${msg("bamOtpTitle")}
    <#elseif section="form">
        <p class="bl-lead">${msg("bamOtpLead")}</p>
        <form id="kc-otp-login-form" class="bl-form" onsubmit="login.disabled = true; return true;" action="${url.loginAction}" method="post">
            <input id="selectedCredentialId" type="hidden" name="selectedCredentialId" value="${otpLogin.selectedCredentialId!''}">
            <#if otpLogin.userOtpCredentials?size gt 1>
                <div class="bl-field">
                    <span class="bl-label">${msg("bamOtpDevice")}</span>
                    <div class="bl-choice-list" role="radiogroup" aria-label="${msg("bamOtpDevice")}">
                        <#list otpLogin.userOtpCredentials as otpCredential>
                            <button type="button" id="kc-otp-credential-${otpCredential?index}" class="bl-choice<#if otpCredential.id == (otpLogin.selectedCredentialId!'')> bl-choice-selected</#if>" role="radio"
                                    aria-checked="${(otpCredential.id == (otpLogin.selectedCredentialId!''))?c}" onclick="toggleOTP(${otpCredential?index}, '${otpCredential.id}')">
                                <span class="bl-choice-icon" aria-hidden="true">&#9201;</span>
                                <span class="bl-choice-body"><span class="bl-choice-title">${otpCredential.userLabel}</span></span>
                            </button>
                        </#list>
                    </div>
                </div>
            </#if>

            <@field.input name="otp" label=msg("loginOtpOneTime") autocomplete="one-time-code" fieldName="totp" autofocus=true />

            <@buttons.actionGroup>
                <@buttons.button id="kc-login" name="login" label="bamOtpVerify" />
            </@buttons.actionGroup>
        </form>
        <script>
            <#outputformat "JavaScript">
            function toggleOTP(index, value) {
                document.getElementById("selectedCredentialId").value = value;
                Array.from(document.querySelectorAll(".bl-choice")).forEach(function (el) {
                    el.classList.remove("bl-choice-selected");
                    el.setAttribute("aria-checked", "false");
                });
                var chosen = document.getElementById("kc-otp-credential-" + index);
                chosen.classList.add("bl-choice-selected");
                chosen.setAttribute("aria-checked", "true");
            }
            </#outputformat>
        </script>
    </#if>
</@layout.registrationLayout>

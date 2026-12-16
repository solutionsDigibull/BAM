<#import "template.ftl" as layout>
<#import "field.ftl" as field>
<#import "buttons.ftl" as buttons>
<#import "password-commons.ftl" as passwordCommons>
<#import "qr-code.ftl" as qr>
<@layout.registrationLayout displayRequiredFields=false displayMessage=!messagesPerField.existsError('totp','userLabel'); section>
<!-- template: login-config-totp.ftl (BuLLM) -->
    <#if section = "header">
        ${msg("bamTotpTitle")}
    <#elseif section = "form">
        <p class="bl-lead">${msg("bamTotpLead")}</p>
        <ol id="kc-totp-settings" class="bl-steps">
            <li class="bl-step">
                <span class="bl-step-no" aria-hidden="true">1</span>
                <div class="bl-step-body">
                    <p>${msg("loginTotpStep1")}</p>
                    <ul id="kc-totp-supported-apps" class="bl-pills">
                        <#list totp.supportedApplications as app>
                            <li>${msg(app)}</li>
                        </#list>
                    </ul>
                </div>
            </li>

            <#if mode?? && mode = "manual">
                <li class="bl-step">
                    <span class="bl-step-no" aria-hidden="true">2</span>
                    <div class="bl-step-body">
                        <p>${msg("loginTotpManualStep2")}</p>
                        <p><code class="bl-secret" id="kc-totp-secret-key">${totp.totpSecretEncoded}</code></p>
                        <p><a href="${totp.qrUrl}" id="mode-barcode">${msg("loginTotpScanBarcode")}</a></p>
                        <p>${msg("loginTotpManualStep3")}</p>
                        <ul class="bl-facts">
                            <li id="kc-totp-type">${msg("loginTotpType")}: ${msg("loginTotp." + totp.policy.type)}</li>
                            <li id="kc-totp-algorithm">${msg("loginTotpAlgorithm")}: ${totp.policy.getAlgorithmKey()}</li>
                            <li id="kc-totp-digits">${msg("loginTotpDigits")}: ${totp.policy.digits}</li>
                            <#if totp.policy.type = "totp">
                                <li id="kc-totp-period">${msg("loginTotpInterval")}: ${totp.policy.period}</li>
                            <#elseif totp.policy.type = "hotp">
                                <li id="kc-totp-counter">${msg("loginTotpCounter")}: ${totp.policy.initialCounter}</li>
                            </#if>
                        </ul>
                    </div>
                </li>
            <#else>
                <li class="bl-step">
                    <span class="bl-step-no" aria-hidden="true">2</span>
                    <div class="bl-step-body">
                        <p>${msg("loginTotpStep2")}</p>
                        <div class="bl-qr">
                            <img id="kc-totp-secret-qr-code" src="data:image/png;base64, ${totp.totpSecretQrCode}" alt="${msg("loginTotpStep2")}" width="164" height="164">
                        </div>
                        <p><a href="${totp.manualUrl}" id="mode-manual">${msg("loginTotpUnableToScan")}</a></p>
                    </div>
                </li>
            </#if>
            <li class="bl-step">
                <span class="bl-step-no" aria-hidden="true">3</span>
                <div class="bl-step-body">
                    <p>${msg("loginTotpStep3")}</p>
                </div>
            </li>
        </ol>

        <form action="${url.loginAction}" class="bl-form" id="kc-totp-settings-form" method="post" novalidate="novalidate">
            <div class="bl-field<#if messagesPerField.existsError('totp')> bl-field-error</#if>">
                <label class="bl-label" for="totp">${msg("authenticatorCode")} <span class="bl-req" aria-hidden="true">&#42;</span></label>
                <input type="text" required id="totp" name="totp" class="bl-input bl-input-code" autocomplete="one-time-code" inputmode="numeric" pattern="[0-9]*" maxlength="12" spellcheck="false"
                       aria-invalid="<#if messagesPerField.existsError('totp')>true</#if>" />
                <div class="bl-error-slot" aria-live="polite">
                    <#if messagesPerField.existsError('totp')><p class="bl-error" id="input-error-otp-code"><span aria-hidden="true">&#9888;</span> ${messagesPerField.get('totp')}</p></#if>
                </div>
                <input type="hidden" id="totpSecret" name="totpSecret" value="${totp.totpSecret}" />
                <#if mode??><input type="hidden" id="mode" name="mode" value="${mode}"/></#if>
            </div>
            <div class="bl-field<#if messagesPerField.existsError('userLabel')> bl-field-error</#if>">
                <label class="bl-label" for="userLabel">${msg("loginTotpDeviceName")}<#if totp.otpCredentials?size gte 1> <span class="bl-req" aria-hidden="true">&#42;</span></#if></label>
                <input type="text" id="userLabel" name="userLabel" class="bl-input" autocomplete="off" aria-invalid="<#if messagesPerField.existsError('userLabel')>true</#if>" />
                <p class="bl-hint">${msg("loginTotpStep3DeviceName")}</p>
                <div class="bl-error-slot" aria-live="polite">
                    <#if messagesPerField.existsError('userLabel')><p class="bl-error" id="input-error-otp-label"><span aria-hidden="true">&#9888;</span> ${messagesPerField.get('userLabel')}</p></#if>
                </div>
            </div>

            <@passwordCommons.logoutOtherSessions/>

            <#if isAppInitiatedAction??>
                <@buttons.actionGroup horizontal=true>
                    <@buttons.button id="saveTOTPBtn" label="doSubmit" />
                    <@buttons.button id="cancelTOTPBtn" name="cancel-aia" label="doCancel" type="secondary" value="true" />
                </@buttons.actionGroup>
            <#else>
                <@buttons.actionGroup>
                    <@buttons.button id="saveTOTPBtn" label="doSubmit" />
                </@buttons.actionGroup>
            </#if>
        </form>
    </#if>
</@layout.registrationLayout>

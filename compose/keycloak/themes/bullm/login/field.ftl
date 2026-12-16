<#-- BuLLM form components. Same macro names and arguments as keycloak.v2 26.8.0 field.ftl (every parent page calls them), BuLLM markup (.bl-*).
     Re-diff the macro signatures against the parent on every Keycloak bump (test_719 pins them). #1282: the password input keeps `required`. -->
<#macro group name label error="" required=false>
<div class="bl-field<#if error?has_content> bl-field-error</#if>">
  <label for="${name}" class="bl-label">${label}<#if required> <span class="bl-req" aria-hidden="true">&#42;</span></#if></label>
  <#nested>
  <div id="input-error-container-${name}" class="bl-error-slot" aria-live="polite">
    <#if error?has_content>
      <p class="bl-error" id="input-error-${name}"><span aria-hidden="true">&#9888;</span> ${error}</p>
    </#if>
  </div>
</div>
</#macro>

<#macro errorIcon error="">
</#macro>

<#macro input name label value="" required=false autocomplete="off" fieldName=name error=messagesPerField.get(fieldName) autofocus=false>
  <@group name=name label=label error=error required=required>
    <input class="bl-input<#if autocomplete == "one-time-code"> bl-input-code</#if>" id="${name}" name="${name}" value="${value}" type="text" autocomplete="${autocomplete}" <#if autofocus>autofocus</#if>
           <#if autocomplete == "one-time-code">inputmode="numeric" pattern="[0-9]*" maxlength="12" spellcheck="false"</#if>
           aria-invalid="<#if error?has_content>true</#if>"/>
  </@group>
</#macro>

<#macro password name label value="" required=false forgotPassword=false fieldName=name error=messagesPerField.get(fieldName) autocomplete="off" autofocus=false>
  <@group name=name label=label error=error required=required>
    <div class="bl-input-wrap">
      <input class="bl-input" id="${name}" name="${name}" value="${value}" type="password" autocomplete="${autocomplete}" <#if autofocus>autofocus</#if> <#if required || autocomplete == "current-password">required</#if>
             aria-invalid="<#if error?has_content>true</#if>"/>
      <button class="bl-input-toggle" type="button" aria-label="${msg('showPassword')}"
              aria-controls="${name}" data-password-toggle
              data-icon-show="${properties.kcFormPasswordVisibilityIconShow}" data-icon-hide="${properties.kcFormPasswordVisibilityIconHide}"
              data-label-show="${msg('showPassword')}" data-label-hide="${msg('hidePassword')}" id="${name}-show-password">
        <i class="${properties.kcFormPasswordVisibilityIconShow}" aria-hidden="true"></i>
      </button>
    </div>
    <#-- Additional helper items -->
    <#nested>
    <#if forgotPassword>
      <p class="bl-aside"><a href="${url.loginResetCredentialsUrl}">${msg("doForgotPassword")}</a></p>
    </#if>
  </@group>
</#macro>

<#macro clipboard name label ariaLabel=label value="" readonly=true>
  <@group name=name label=label>
    <div class="${properties.kcCodeClipboardCopyClass}" id="kc-${name}-clipboard">
      <div class="${properties.kcCodeClipboardCopyGroupClass}">
        <div class="${properties.kcInputGroup}">
          <div class="${properties.kcInputGroupItemClass}">
            <button 
              class="${properties.kcFormPasswordVisibilityButtonClass}" 
              type="button" 
              aria-label="${msg("code-clipboard-label")}"
              aria-expanded="false"
              aria-controls="kc-${name}-content"
              data-icon-expanded-class="${properties.kcAngleDownIconClass}"
              data-icon-collapsed-class="${properties.kcAngleRightIconClass}"
              data-expanded-class="${properties.kcExpandedClass}"
              id="kc-${name}-toggle"
            >
              <i id="kc-${name}-toggle-icon" class="${properties.kcAngleRightIconClass}" aria-hidden="true"></i>
            </button>
          </div>
          <div class="${properties.kcInputGroupItemClass} ${properties.kcFill}">
            <span class="${properties.kcInputClass} <#if readonly>${properties.kcFormReadOnlyClass}</#if>">
              <input
                id="${name}"
                name="${name}"
                value="${value}"
                type="text"
                <#if readonly>readonly</#if>
                aria-label="${ariaLabel}"
              />
            </span>
          </div>
          <div class="${properties.kcInputGroupItemClass}">
            <button
              class="${properties.kcFormPasswordVisibilityButtonClass}"
              type="button"
              aria-label="${msg("code-copy-label")}"
              data-icon-success="${properties.kcCheckIconClass}"
              data-icon-failure="${properties.kcInputErrorIconClass}"
              data-success-label="${msg("code-copy-success")}"
              data-failure-label="${msg("code-copy-failure")}"
              id="kc-${name}-copy-button"
            >
              <i id="kc-${name}-copy-icon" class="${properties.kcCopyIconClass}" aria-hidden="true"></i>
            </button>
          </div>
        </div>
      </div>
      <div class="${properties.kcCodeClipboardCopyContentClass}" id="kc-${name}-content" hidden>
        <pre><code aria-label="${ariaLabel}">${value}</code></pre>
      </div>
    </div>
  </@group>
</#macro>

<#macro checkbox name label value=false required=false>
  <label for="${name}" class="bl-check">
    <input type="checkbox" id="${name}" name="${name}" <#if value>checked</#if> />
    <span class="bl-check-label">${label}<#if required> <span class="bl-req" aria-hidden="true">&#42;</span></#if></span>
  </label>
</#macro>

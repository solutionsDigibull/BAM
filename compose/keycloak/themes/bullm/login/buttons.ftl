<#-- BuLLM buttons. Same macros as keycloak.v2 26.8.0 buttons.ftl (the parent pages call them). -->
<#macro actionGroup horizontal=false>
  <div class="bl-actions<#if horizontal> bl-actions-row</#if>">
    <#nested>
  </div>
</#macro>

<#macro button label id="" name="" type="primary" fullWidth=true class=[] extra...>
  <button class="bl-btn bl-btn-${type}<#if fullWidth> bl-btn-block</#if><#list class as c> ${properties[c]!c}</#list>" name="${name}" id="${id}"
          type="submit" <#list extra as attrName, attrVal>${attrName}="${attrVal}"</#list>>
  ${msg(label)}
  </button>
</#macro>

<#macro buttonLink href label id="" class=["kcButtonSecondaryClass", "kcButtonBlockClass"]>
  <a id="${id}" href="${href}" class="bl-btn bl-btn-secondary bl-btn-block">${msg(label)}</a>
</#macro>

<#macro loginButton>
  <@buttons.actionGroup>
    <@buttons.button id="kc-login" name="login" label="doLogIn" />
  </@buttons.actionGroup>
</#macro>

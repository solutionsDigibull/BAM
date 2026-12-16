<#import "field.ftl" as field>
<#import "footer.ftl" as loginFooter>
<#import "theme-resources.ftl" as themeResourceTags>
<#macro username>
  <div class="bl-identity" id="kc-attempted-username-chip">
    <span class="bl-identity-avatar" aria-hidden="true">${(auth.attemptedUsername!"?")?substring(0,1)?upper_case}</span>
    <span class="bl-identity-name" id="kc-attempted-username">${auth.attemptedUsername}</span>
    <a id="reset-login" class="bl-identity-switch" href="${url.loginRestartFlowUrl}">${msg("restartLoginTooltip")}</a>
  </div>
</#macro>

<#macro registrationLayout bodyClass="" displayInfo=false displayMessage=true displayRequiredFields=false>
<!DOCTYPE html>
<html class="${properties.kcHtmlClass!}" lang="${lang}"<#if realm.internationalizationEnabled> dir="${(locale.rtl)?then('rtl','ltr')}"</#if>>

<head>
    <meta charset="utf-8">
    <meta http-equiv="Content-Type" content="text/html; charset=UTF-8" />
    <meta name="color-scheme" content="light${darkMode?then(' dark', '')}">
    <meta name="viewport" content="width=device-width, initial-scale=1">

    <#if properties.meta?has_content>
        <#list properties.meta?split(' ') as meta>
            <meta name="${meta?split('==')[0]}" content="${meta?split('==')[1]}"/>
        </#list>
    </#if>
    <title>${title!}</title>
    <#if themeResources?? && themeResources.favicons?has_content>
        <@themeResourceTags.renderFavicons themeResources.favicons url.resourcesPath />
    <#else>
        <link rel="icon" href="${url.resourcesPath}/img/favicon.ico" />
    </#if>
    <#if themeResources?? && themeResources.stylesCommon?has_content>
        <@themeResourceTags.renderStyles themeResources.stylesCommon url.resourcesCommonPath />
    <#elseif properties.stylesCommon?has_content>
        <#list properties.stylesCommon?split(' ') as style>
            <link href="${url.resourcesCommonPath}/${style}" rel="stylesheet" />
        </#list>
    </#if>
    <#if themeResources?? && themeResources.styles?has_content>
        <@themeResourceTags.renderStyles themeResources.styles url.resourcesPath />
    <#elseif properties.styles?has_content>
        <#list properties.styles?split(' ') as style>
            <link href="${url.resourcesPath}/${style}" rel="stylesheet" />
        </#list>
    </#if>
    <script type="importmap">
        {
            "imports": {
                "rfc4648": "${url.resourcesCommonPath}/vendor/rfc4648/rfc4648.js"
            }
        }
    </script>
    <#if darkMode>
      <script type="module" async blocking="render">
          <#outputformat "JavaScript">
          const DARK_MODE_CLASS = ${properties.kcDarkModeClass?c};
          const mediaQuery = window.matchMedia("(prefers-color-scheme: dark)");

          updateDarkMode(mediaQuery.matches);
          mediaQuery.addEventListener("change", (event) => updateDarkMode(event.matches));

          function updateDarkMode(isEnabled) {
            const { classList } = document.documentElement;

            if (isEnabled) {
              classList.add(DARK_MODE_CLASS);
            } else {
              classList.remove(DARK_MODE_CLASS);
            }
          }
          </#outputformat>
      </script>
    </#if>
    <#if themeResources?? && themeResources.scripts?has_content>
        <@themeResourceTags.renderScripts themeResources.scripts url.resourcesPath "text/javascript" />
    <#elseif properties.scripts?has_content>
        <#list properties.scripts?split(' ') as script>
            <script src="${url.resourcesPath}/${script}" type="text/javascript"></script>
        </#list>
    </#if>
    <#if scripts??>
        <#list scripts as script>
            <script src="${script}" type="text/javascript"></script>
        </#list>
    </#if>
    <script type="module" src="${url.resourcesPath}/js/passwordVisibility.js"></script>
    <script type="module">
        <#outputformat "JavaScript">
        import { startSessionPolling } from ${(url.resourcesPath + "/js/authChecker.js")?c};

        startSessionPolling(
            ${url.ssoLoginInOtherTabsUrl?c}
        );
        </#outputformat>
    </script>
    <script type="module">
        document.addEventListener("click", (event) => {
            const link = event.target.closest("a[data-once-link]");

            if (!link) {
                return;
            }

            if (link.getAttribute("aria-disabled") === "true") {
                event.preventDefault();
                return;
            }

            const { disabledClass } = link.dataset;

            if (disabledClass) {
                link.classList.add(...disabledClass.trim().split(/\s+/));
            }

            link.setAttribute("role", "link");
            link.setAttribute("aria-disabled", "true");
        });
    </script>
    <#if authenticationSession??>
        <script type="module">
             <#outputformat "JavaScript">
            import { checkAuthSession } from ${(url.resourcesPath + "/js/authChecker.js")?c};

            checkAuthSession(
                ${authenticationSession.authSessionIdHash?c}
            );
            </#outputformat>
        </script>
    </#if>
    <script>
      // Workaround for https://bugzilla.mozilla.org/show_bug.cgi?id=1404468
      const isFirefox = true;
    </script>
</head>

<body id="keycloak-bg" class="${properties.kcBodyClass!}" data-page-id="login-${pageId}">
<div class="bullm-page">
<div class="bullm-card">
  <aside class="bullm-panel" aria-label="BuLLM workspace">
    <img src="${url.resourcesPath}/img/bull-panel.png" alt="" class="bullm-panel-art" width="580" height="440">
    <div class="bullm-panel-body">
      <ul class="bullm-chips" aria-label="Product areas"><li>Four stages</li><li>FDE Workbench</li><li>Sandbox</li></ul>
      <div class="bullm-quote">
        <p class="bullm-quote-head">From discovery document to certified skill, in one pipeline.</p>
        <p class="bullm-quote-flow">Ingest &gt; Retrieve &gt; Build &gt; Validate</p>
      </div>
    </div>
  </aside>
  <div class="bullm-form-side">
    <div class="bl-shell">
      <header class="bl-brand" id="kc-header">
        <picture>
          <source media="(prefers-color-scheme: light)" srcset="${url.resourcesPath}/img/bullm-wordmark-light.png">
          <img src="${url.resourcesPath}/img/bullm-wordmark-dark.png" alt="BuLLM. Enterprise Workflows. Intelligently Done." class="bullm-lockup" width="215">
        </picture>
      </header>
      <main class="bl-main">
        <div class="bl-head">
          <h1 class="bl-title" id="kc-page-title"><#nested "header"></h1>
          <#if realm.internationalizationEnabled && locale.supported?size gt 1>
            <select class="bl-select" aria-label="${msg("languages")}" id="login-select-toggle" onchange="if (this.value) window.location.href=this.value">
              <#list locale.supported?sort_by("label") as l>
                <option value="${l.url}" ${(l.languageTag == locale.currentLanguageTag)?then('selected','')}>${l.label}</option>
              </#list>
            </select>
          </#if>
        </div>
        <div class="bl-body">
          <#if displayRequiredFields>
            <p class="bl-hint"><span class="bl-req">*</span> ${msg("requiredFields")}</p>
          </#if>
          <#if auth?has_content && auth.showUsername() && !auth.showResetCredentials()>
            <#nested "show-username">
            <@username />
          </#if>

          <#-- App-initiated actions should not see warning messages about the need to complete the action during login. -->
          <#if displayMessage && message?has_content && (message.type != 'warning' || !isAppInitiatedAction??)>
            <div class="bl-alert bl-alert-${message.type}" role="<#if message.type = 'error'>alert<#else>status</#if>">
              <span class="bl-alert-icon" aria-hidden="true"><#if message.type = 'success'>&#10003;<#elseif message.type = 'warning'>!<#elseif message.type = 'error'>&#10005;<#else>i</#if></span>
              <span class="bl-alert-text kc-feedback-text">${kcSanitize(message.summary)?no_esc}</span>
            </div>
          </#if>

          <#nested "form">

          <#if auth?has_content && auth.showTryAnotherWayLink()>
            <form id="kc-select-try-another-way-form" action="${url.loginAction}" method="post" novalidate="novalidate">
              <input type="hidden" name="tryAnotherWay" value="on"/>
              <a id="try-another-way" class="bl-btn bl-btn-ghost" href="javascript:document.forms['kc-select-try-another-way-form'].requestSubmit()">${msg("doTryAnotherWay")}</a>
            </form>
          </#if>

          <#if switchOrganizationEnabled?? && switchOrganizationEnabled>
            <form id="kc-switch-organization-form" action="${url.loginAction}" method="post" novalidate="novalidate">
              <input type="hidden" name="switchOrganization" value="true"/>
              <a id="switch-organization" class="bl-btn bl-btn-ghost" href="javascript:document.forms['kc-switch-organization-form'].requestSubmit()">${msg("doSwitchOrganization")}</a>
            </form>
          </#if>

          <#nested "socialProviders">

          <#if displayInfo>
            <div id="kc-info" class="bl-info">
              <div id="kc-info-wrapper"><#nested "info"></div>
            </div>
          </#if>
        </div>
        <footer class="bl-foot"><@loginFooter.content/></footer>
      </main>
    </div>
  </div>
</div>
</div>
</body>
</html>
</#macro>

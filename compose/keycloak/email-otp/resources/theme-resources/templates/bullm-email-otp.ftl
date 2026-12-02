<#import "template.ftl" as layout>
<@layout.registrationLayout displayMessage=false; section>
  <#if section == "header">
    Verify your email code
  <#elseif section == "form">
    <#if otpError?has_content><p role="alert">${otpError}</p></#if>
    <form method="post" action="${url.loginAction}">
      <label for="code">Six-digit sign-in code</label>
      <input id="code" name="code" autocomplete="one-time-code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" required autofocus>
      <button type="submit" name="operation" value="verify">Verify code</button>
      <button type="submit" name="operation" value="resend" formnovalidate>Resend code</button>
    </form>
  </#if>
</@layout.registrationLayout>

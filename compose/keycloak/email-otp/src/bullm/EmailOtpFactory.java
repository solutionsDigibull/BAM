package bullm;

import java.nio.file.Path;
import java.util.List;
import org.keycloak.Config;
import org.keycloak.authentication.Authenticator;
import org.keycloak.authentication.AuthenticatorFactory;
import org.keycloak.models.AuthenticationExecutionModel.Requirement;
import org.keycloak.models.KeycloakSession;
import org.keycloak.models.KeycloakSessionFactory;
import org.keycloak.provider.ProviderConfigProperty;

public final class EmailOtpFactory implements AuthenticatorFactory {
    private Path keyFile;
    @Override public void init(Config.Scope config) {
        keyFile = Path.of(config.get("key-file", "/run/secrets/login_otp_hmac_key"));
    }
    @Override public Authenticator create(KeycloakSession session) { return new EmailOtp(keyFile); }
    @Override public String getId() { return EmailOtp.ID; }
    @Override public String getDisplayType() { return "BuLLM Email OTP"; }
    @Override public String getHelpText() { return "Verifies a session-bound code sent to a verified email address."; }
    @Override public String getReferenceCategory() { return "bullm-email-otp"; }
    @Override public List<ProviderConfigProperty> getConfigProperties() { return List.of(); }
    @Override public Requirement[] getRequirementChoices() { return new Requirement[] {Requirement.REQUIRED, Requirement.DISABLED}; }
    @Override public boolean isConfigurable() { return false; }
    @Override public boolean isUserSetupAllowed() { return false; }
    @Override public void postInit(KeycloakSessionFactory factory) { }
    @Override public void close() { }
}

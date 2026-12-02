package bullm;

import jakarta.ws.rs.core.Response;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.HexFormat;
import java.util.Locale;
import java.util.UUID;
import java.util.function.LongSupplier;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.keycloak.authentication.AuthenticationFlowContext;
import org.keycloak.authentication.AuthenticationFlowError;
import org.keycloak.authentication.Authenticator;
import org.keycloak.email.EmailException;
import org.keycloak.email.EmailSenderProvider;
import org.keycloak.models.KeycloakSession;
import org.keycloak.models.RealmModel;
import org.keycloak.models.SingleUseObjectProvider;
import org.keycloak.models.UserModel;

final class EmailOtp implements Authenticator {
    static final String ID = "bullm-email-otp";
    private static final String CHALLENGE = ID + ".challenge";
    private static final String DIGEST = ID + ".digest";
    private static final String EXPIRES = ID + ".expires";
    private static final SecureRandom RANDOM = new SecureRandom();
    private final byte[] key;
    private final LongSupplier clock;

    EmailOtp(Path keyFile) {
        this(keyFile, System::currentTimeMillis);
    }

    EmailOtp(Path keyFile, LongSupplier clock) {
        this.clock = clock;
        try {
            key = HexFormat.of().parseHex(Files.readString(keyFile).strip());
            if (key.length != 32) {
                throw new IllegalStateException("Email OTP key must be 32 bytes");
            }
        } catch (IOException | IllegalArgumentException e) {
            throw new IllegalStateException("Email OTP key is unavailable or invalid");
        }
    }

    private byte[] digest(String payload) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(key, "HmacSHA256"));
            return mac.doFinal(payload.getBytes(StandardCharsets.UTF_8));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("Cannot calculate Email OTP digest", e);
        }
    }

    private String sessionKey(AuthenticationFlowContext context) {
        var auth = context.getAuthenticationSession();
        return ID + ":" + context.getRealm().getId() + ":" +
            auth.getParentSession().getId() + ":" + auth.getTabId();
    }

    private byte[] codeDigest(AuthenticationFlowContext context, String challenge, String code) {
        var user = context.getUser();
        return digest(sessionKey(context) + "\n" + user.getId() + "\n" +
            user.getEmail() + "\n" + challenge + "\n" + code);
    }

    private Response form(AuthenticationFlowContext context, String error) {
        var form = context.form().setAttribute("otpError", error == null ? "" : error);
        return form.createForm("bullm-email-otp.ftl");
    }

    private boolean takeSlot(SingleUseObjectProvider store, String prefix, int max, long seconds) {
        for (int i = 0; i < max; i++) {
            if (store.putIfAbsent(prefix + ":" + i, seconds)) {
                return true;
            }
        }
        return false;
    }

    private void send(AuthenticationFlowContext context) {
        var user = context.getUser();
        if (user.getEmail() == null || !user.isEmailVerified()) {
            context.failure(AuthenticationFlowError.INVALID_USER, form(context, "Email verification is required."));
            return;
        }
        var store = context.getSession().singleUseObjects();
        String email = user.getEmail().toLowerCase(Locale.ROOT);
        String recipient = HexFormat.of().formatHex(digest(context.getRealm().getId() + "\n" + email));
        if (!store.putIfAbsent(sessionKey(context) + ":resend", 60)
            || !takeSlot(store, ID + ":recipient:" + recipient, 5, 900)) {
            context.challenge(form(context, "A code was sent recently. Wait before trying again."));
            return;
        }
        String code = String.format(Locale.ROOT, "%06d", RANDOM.nextInt(1_000_000));
        String challenge = UUID.randomUUID().toString();
        var auth = context.getAuthenticationSession();
        String previous = auth.getAuthNote(CHALLENGE);
        if (previous != null && !store.putIfAbsent(sessionKey(context) + ":" + previous + ":used", 300)) {
            context.challenge(form(context, "This challenge is no longer available."));
            return;
        }
        auth.removeAuthNote(CHALLENGE);
        try {
            context.getSession().getProvider(EmailSenderProvider.class).send(
                context.getRealm().getSmtpConfig(), user, "Your BuLLM sign-in code",
                "Your BuLLM sign-in code is " + code + ". It expires in five minutes.", null);
        } catch (EmailException e) {
            context.challenge(form(context, "Could not send the sign-in code. Try again later."));
            return;
        }
        auth.setAuthNote(DIGEST, HexFormat.of().formatHex(codeDigest(context, challenge, code)));
        auth.setAuthNote(EXPIRES, Long.toString(clock.getAsLong() + 300_000));
        auth.setAuthNote(CHALLENGE, challenge);
        context.challenge(form(context, null));
    }

    private void restartLogin(AuthenticationFlowContext context) {
        var auth = context.getAuthenticationSession();
        var store = context.getSession().singleUseObjects();
        String challenge = auth.getAuthNote(CHALLENGE);
        if (challenge != null) {
            store.putIfAbsent(sessionKey(context) + ":" + challenge + ":used", 300);
        }
        auth.removeAuthNote(CHALLENGE);
        auth.removeAuthNote(DIGEST);
        auth.removeAuthNote(EXPIRES);
        for (int i = 0; i < 3; i++) {
            store.remove(sessionKey(context) + ":attempt:" + i);
        }
        store.remove(sessionKey(context) + ":resend");
        context.resetFlow();
    }

    @Override public void authenticate(AuthenticationFlowContext context) {
        if (context.getAuthenticationSession().getAuthNote(CHALLENGE) != null) {
            context.challenge(form(context, null));
        } else {
            send(context);
        }
    }

    private boolean expired(String deadline) {
        try {
            return clock.getAsLong() >= Long.parseLong(deadline);
        } catch (NumberFormatException e) {
            return true;
        }
    }

    @Override public void action(AuthenticationFlowContext context) {
        var data = context.getHttpRequest().getDecodedFormParameters();
        if ("resend".equals(data.getFirst("operation"))) {
            send(context);
            return;
        }
        var auth = context.getAuthenticationSession();
        String challenge = auth.getAuthNote(CHALLENGE);
        String expectedDigest = auth.getAuthNote(DIGEST);
        String deadline = auth.getAuthNote(EXPIRES);
        if (challenge == null || expectedDigest == null || !expectedDigest.matches("[a-f0-9]{64}")
            || expired(deadline)) {
            context.challenge(form(context, "This code expired. Request a new code."));
            return;
        }
        var store = context.getSession().singleUseObjects();
        String prefix = sessionKey(context) + ":" + challenge;
        if (!takeSlot(store, sessionKey(context) + ":attempt", 3, 900)) {
            restartLogin(context);
            return;
        }
        String code = data.getFirst("code");
        if (context.getUser().isEmailVerified() && code != null && code.matches("[0-9]{6}")
            && MessageDigest.isEqual(codeDigest(context, challenge, code),
                HexFormat.of().parseHex(expectedDigest))
            && store.putIfAbsent(prefix + ":used", 300)) {
            auth.removeAuthNote(CHALLENGE);
            auth.removeAuthNote(DIGEST);
            auth.removeAuthNote(EXPIRES);
            context.success();
            return;
        }
        if (store.contains(sessionKey(context) + ":attempt:2")) {
            restartLogin(context);
        } else {
            context.challenge(form(context, "The sign-in code is incorrect."));
        }
    }

    @Override public boolean requiresUser() { return true; }
    @Override public boolean configuredFor(KeycloakSession s, RealmModel r, UserModel u) { return true; }
    @Override public void setRequiredActions(KeycloakSession s, RealmModel r, UserModel u) { }
    @Override public void close() { }
}

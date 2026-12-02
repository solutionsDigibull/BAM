package bullm;

import java.lang.reflect.Proxy;
import java.nio.file.Files;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.atomic.AtomicLong;
import java.util.regex.Pattern;
import jakarta.ws.rs.core.MultivaluedHashMap;
import org.keycloak.authentication.AuthenticationFlowContext;
import org.keycloak.email.EmailSenderProvider;
import org.keycloak.forms.login.LoginFormsProvider;
import org.keycloak.http.HttpRequest;
import org.keycloak.models.KeycloakSession;
import org.keycloak.models.RealmModel;
import org.keycloak.models.SingleUseObjectProvider;
import org.keycloak.models.UserModel;
import org.keycloak.sessions.AuthenticationSessionModel;
import org.keycloak.sessions.RootAuthenticationSessionModel;

public final class EmailOtpTest {
    interface Call { Object invoke(String method, Object[] args); }

    static <T> T stub(Class<T> type, Call call) {
        return type.cast(Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[] {type},
            (proxy, method, args) -> call.invoke(method.getName(), args)));
    }

    static final class Fixture {
        final AtomicLong now = new AtomicLong(1_000_000);
        final Map<String, String> notes = new HashMap<>();
        final Map<String, Long> used = new HashMap<>();
        final MultivaluedHashMap<String, String> data = new MultivaluedHashMap<>();
        String code;
        String rootId = "root";
        String userId = "user";
        String email = "person@example.test";
        int sends;
        int successes;
        int resets;
        boolean verified = true;
        final AuthenticationFlowContext context;

        Fixture() {
            var store = stub(SingleUseObjectProvider.class, (method, args) -> {
                String name = (String) args[0];
                if (method.equals("putIfAbsent")) {
                    if (used.getOrDefault(name, 0L) > now.get()) return false;
                    used.put(name, now.get() + ((Number) args[1]).longValue() * 1000);
                    return true;
                }
                if (method.equals("contains")) return used.getOrDefault(name, 0L) > now.get();
                if (method.equals("remove")) used.remove(name);
                return null;
            });
            var sender = stub(EmailSenderProvider.class, (method, args) -> {
                var match = Pattern.compile("[0-9]{6}").matcher((String) args[3]);
                if (!match.find()) throw new AssertionError("Missing code in test email");
                code = match.group();
                sends++;
                return null;
            });
            var session = stub(KeycloakSession.class, (method, args) -> switch (method) {
                case "singleUseObjects" -> store;
                case "getProvider" -> sender;
                default -> null;
            });
            var root = stub(RootAuthenticationSessionModel.class, (method, args) -> rootId);
            var auth = stub(AuthenticationSessionModel.class, (method, args) -> switch (method) {
                case "getParentSession" -> root;
                case "getTabId" -> "tab";
                case "getAuthNote" -> notes.get((String) args[0]);
                case "setAuthNote" -> { notes.put((String) args[0], (String) args[1]); yield null; }
                case "removeAuthNote" -> { notes.remove((String) args[0]); yield null; }
                default -> null;
            });
            var user = stub(UserModel.class, (method, args) -> switch (method) {
                case "getId" -> userId;
                case "getEmail" -> email;
                case "isEmailVerified" -> verified;
                default -> null;
            });
            var realm = stub(RealmModel.class, (method, args) ->
                method.equals("getId") ? "realm" : Map.of());
            LoginFormsProvider[] forms = new LoginFormsProvider[1];
            forms[0] = stub(LoginFormsProvider.class, (method, args) ->
                method.equals("setAttribute") ? forms[0] : null);
            var request = stub(HttpRequest.class, (method, args) -> data);
            context = stub(AuthenticationFlowContext.class, (method, args) -> switch (method) {
                case "getSession" -> session;
                case "getAuthenticationSession" -> auth;
                case "getUser" -> user;
                case "getRealm" -> realm;
                case "getHttpRequest" -> request;
                case "form" -> forms[0];
                case "success" -> { successes++; yield null; }
                case "resetFlow" -> { resets++; yield null; }
                default -> null;
            });
        }

        void submit(EmailOtp otp, String candidate) {
            data.putSingle("operation", "verify");
            data.putSingle("code", candidate);
            otp.action(context);
        }
    }

    static void check(boolean value, String detail) {
        if (!value) throw new AssertionError(detail);
    }

    public static void main(String[] args) throws Exception {
        var file = Files.createTempFile("fixture-otp-key", ".txt");
        try {
            Files.writeString(file, "ab".repeat(32));
            var expiry = new Fixture();
            var otp = new EmailOtp(file, expiry.now::get);
            otp.authenticate(expiry.context);
            expiry.now.addAndGet(300_000);
            expiry.submit(otp, expiry.code);
            check(expiry.successes == 0, "Expiry boundary accepted code");

            var resend = new Fixture();
            otp = new EmailOtp(file, resend.now::get);
            otp.authenticate(resend.context);
            String firstChallenge = resend.notes.get("bullm-email-otp.challenge");
            resend.data.putSingle("operation", "resend");
            otp.action(resend.context);
            check(resend.sends == 1, "Resend cooldown was bypassed");
            resend.now.addAndGet(60_000);
            otp.action(resend.context);
            check(resend.sends == 2, "Resend did not recover after cooldown");
            check(resend.used.containsKey("bullm-email-otp:realm:root:tab:" + firstChallenge + ":used"),
                "Resend failed to invalidate previous challenge");
            resend.submit(otp, resend.code);
            check(resend.successes == 1, "Valid code rejected");
            resend.submit(otp, resend.code);
            check(resend.successes == 1, "Completed code replay succeeded");

            var binding = new Fixture();
            otp = new EmailOtp(file, binding.now::get);
            otp.authenticate(binding.context);
            binding.email = "other@example.test";
            binding.submit(otp, binding.code);
            check(binding.successes == 0, "Code survived email replacement");
            for (String note : new String[] {"digest", "expires"}) {
                var incomplete = new Fixture();
                otp = new EmailOtp(file, incomplete.now::get);
                otp.authenticate(incomplete.context);
                incomplete.notes.remove("bullm-email-otp." + note);
                incomplete.submit(otp, incomplete.code);
                check(incomplete.successes == 0, "Incomplete challenge was accepted");
            }

            for (boolean changeUser : new boolean[] {true, false}) {
                var changed = new Fixture();
                otp = new EmailOtp(file, changed.now::get);
                otp.authenticate(changed.context);
                if (changeUser) changed.userId = "other-user";
                else changed.rootId = "other-session";
                changed.submit(otp, changed.code);
                check(changed.successes == 0, "Code survived user/session replacement");
            }

            var rate = new Fixture();
            otp = new EmailOtp(file, rate.now::get);
            otp.authenticate(rate.context);
            rate.data.putSingle("operation", "resend");
            for (int i = 0; i < 5; i++) {
                rate.now.addAndGet(60_000);
                otp.action(rate.context);
            }
            check(rate.sends == 5, "Address exceeded five sends per fifteen minutes");
            rate.now.addAndGet(900_000);
            otp.action(rate.context);
            check(rate.sends == 6, "Address remained blocked after the send window expired");

            var unverified = new Fixture();
            unverified.verified = false;
            otp = new EmailOtp(file, unverified.now::get);
            otp.authenticate(unverified.context);
            check(unverified.sends == 0, "Unverified address received a login code");
            System.out.println("PASS: expiry, cooldown, invalidation, replay, binding, send limit and verified email");
        } finally {
            Files.deleteIfExists(file);
        }
    }
}

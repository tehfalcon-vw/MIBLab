import java.io.FileInputStream;
import java.io.InputStream;
import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.Properties;
import java.util.Set;

/**
 * Offline Delphi probe for unanswered vehicle diagnosis requests.
 * Use the target's defaults and callback, optionally supplying bench coding, adaptation and menu flags.
 * Keep this source within the J9 Foundation 1.1 subset (no StringBuilder).
 */
public final class DiagnosticBridge extends Thread {
    private static final String SERVICES =
        "de.vw.mib.asl.framework.internal.diagnosis.api.impl.DiagnosisServicesProvider";
    private static final String IDENTIFIER =
        "de.vw.mib.asl.framework.internal.diagnosis.config.util.Identifier";

    private static Object read(Class cls, Object object, String fieldName) throws Exception {
        Field field = cls.getDeclaredField(fieldName);
        field.setAccessible(true);
        return field.get(object);
    }

    private static Object read(Object object, String fieldName) throws Exception {
        return read(object.getClass(), object, fieldName);
    }

    private static byte[] value(Properties properties, String key) {
        String text = properties.getProperty(key);
        if (text == null || text.length() == 0 || text.length() % 2 != 0)
            throw new IllegalArgumentException(key);
        byte[] data = new byte[text.length() / 2];
        for (int i = 0; i < data.length; i++)
            data[i] = (byte)Integer.parseInt(text.substring(2 * i, 2 * i + 2), 16);
        return data;
    }

    private static String hex(byte[] data) {
        String digits = "0123456789ABCDEF";
        StringBuffer text = new StringBuffer(data.length * 2);
        for (int i = 0; i < data.length; i++) {
            text.append(digits.charAt((data[i] & 255) >> 4));
            text.append(digits.charAt(data[i] & 15));
        }
        return text.toString();
    }

    // The original onDataRead still runs PropertyFileManager.merge and the
    // std2 parser. Never write diagApi.properties or the profile.
    private static byte[] override(byte[] fallback, String name, String label) {
        java.io.File file = new java.io.File("/labmedia", name);
        if (!file.isFile()) return fallback;
        try {
            byte[] raw = new byte[fallback.length];
            java.io.DataInputStream in = new java.io.DataInputStream(new FileInputStream(file));
            try {
                in.readFully(raw);
                if (in.read() != -1) throw new java.io.IOException("Unexpected trailing bytes");
            } finally { in.close(); }
            System.out.println(label.concat("-INPUT ").concat(hex(raw)));
            return raw;
        } catch (java.io.IOException e) {
            System.out.println(label.concat("-REJECTED ").concat(e.toString()));
            return fallback;
        }
    }

    private Object waitForProvider() throws Exception {
        Thread.sleep(8000);
        Class factory = Class.forName(SERVICES);
        for (int i = 0; i < 1500; i++) {
            Object services = read(factory, null, "services");
            if (services != null) {
                Object target = read(services, "adaptionApi");
                if (target != null) {
                    Object provider = read(target, "diagnosisDataProvider");
                    if (provider != null) return provider;
                }
            }
            Thread.sleep(100);
        }
        throw new IllegalStateException("Delphi diagnosis service unavailable");
    }

    public void run() {
        try {
            Object provider = waitForProvider();
            Set requested = (Set)read(provider, "requestedDiagnosisData");
            Object cache = read(provider, "mapDiagnosisIdentifier2CachedData");
            Method contains = cache.getClass().getMethod("containsKey", new Class[] {Object.class});
            contains.setAccessible(true);
            Method response = provider.getClass().getDeclaredMethod("onDataRead",
                new Class[] {Integer.TYPE, Long.TYPE, Integer.TYPE, (new byte[0]).getClass()});
            response.setAccessible(true);
            Constructor id = Class.forName(IDENTIFIER).getDeclaredConstructor(
                new Class[] {Integer.TYPE, Long.TYPE});
            id.setAccessible(true);

            Properties defaults = new Properties();
            InputStream in = new FileInputStream("/extbin/apps/hmi/HMI/config/diagApi.properties");
            try { defaults.load(in); } finally { in.close(); }

            int[] namespaces = {52166966, 52166966, 28442848, 28180695, 28442848};
            int[] keys = {201, 202, 100, 1, 101};
            String[] names = {"languages.value", "further_data.value", "adaptation.value",
                              "coding.value", "car_function.value"};
            String[] files = {"languages", "further", "adaptation", "coding", "menu"};
            String[] labels = {"MIBLAB-LANGUAGES", "MIBLAB-FURTHER", "MIBLAB-ADAPTATION", "MIBLAB-CODING", "MIBLAB-MENU"};
            boolean[] seen = new boolean[keys.length];
            Object[][] ids = new Object[keys.length][];
            Object[] identifiers = new Object[keys.length];
            for (int i = 0; i < keys.length; i++) {
                ids[i] = new Object[] {new Integer(namespaces[i]), new Long(keys[i])};
                identifiers[i] = id.newInstance(ids[i]);
            }
            // Preserve stock probing when the optional CarFuncAdap overlay is absent.
            int remaining = keys.length;
            if (!new java.io.File("/labmedia/menu").isFile()) seen[--remaining] = true;
            for (int poll = 0; poll < 1200 && remaining > 0; poll++) {
                Thread.sleep(150);
                for (int i = 0; i < keys.length; i++) {
                    Object key = identifiers[i];
                    if (seen[i] || !requested.contains(key)) continue;
                    Thread.sleep(100);
                    seen[i] = true;
                    remaining--;
                    if (Boolean.TRUE.equals(contains.invoke(cache, new Object[] {key}))) continue;
                    byte[] data = value(defaults, names[i]);
                    String label = labels[i];
                    if (label != null) data = override(data, files[i], label);
                    response.invoke(provider, new Object[] {
                        ids[i][0], ids[i][1], new Integer(0), data});
                    if (label != null) System.out.println(label.concat("-RESPONSE ").concat(hex(data)));
                    System.out.println("MIBLAB-DIAG ".concat(names[i]));
                }
            }
        } catch (Throwable problem) {
            System.out.println("MIBLAB-DIAG-ERROR");
            problem.printStackTrace();
            if (problem instanceof InvocationTargetException)
                ((InvocationTargetException)problem).getTargetException().printStackTrace();
        }
    }

    public static void main(String[] args) throws Exception {
        // StartDomainsOperation reads this once before workshop startup.
        if (new java.io.File("/labmedia/native").length() > 1)
            System.getProperties().put("domainTimeout", "5000");
        if (new java.io.File("/proc/boot/live.sh").exists()) {
            ((Thread)Class.forName("TouchBridge").newInstance()).start();
            ((Thread)Class.forName("DelphiVehicle").newInstance()).start();
        }
        DiagnosticBridge bridge = new DiagnosticBridge();
        bridge.setName("Lab-Diagnosis");
        bridge.start();
        Class.forName("de.vw.mib.MIBMain").getMethod("main", new Class[] {args.getClass()})
            .invoke(null, new Object[] {args});
    }
}

import java.lang.reflect.Field;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.List;
import java.io.File;
import java.io.FileInputStream;

/**
 * P0478T standalone startup bridge. Keep stock J9, MIBMain, JDSI and ASL.
 * Standalone runs lack PersMaster. Native J5 serves the AM/FM records.
 */
@SuppressWarnings({"rawtypes", "unchecked"})
public final class TechnisatDsi extends Thread implements InvocationHandler {
    private Object persistenceProxy;
    private Object persistenceListener;
    private Object persistenceService;
    private Object missingKey;
    private Method readReply;
    private Method readIntReply;
    private int reads;
    private boolean vaultClock;
    private static native int vaultBusy();
    private final boolean nativeJ5 = new File("/labgl/labwait").isFile();
    private final byte[][] overrides = new byte[5][];
    private Object success;

    // TargetDiagnosis.requestCoding, requestAdaptation and requestCarFuncAdap.
    // PropertyFileManager applies the stock per-record mask before readback.
    private static final String[] records = {"coding", "adaptation", "menu", "languages", "further"};
    private static final String[] markers = {"LAB-CODING", "LAB-ADAPTATION", "LAB-MENU", "LAB-LANGUAGES", "LAB-FURTHER"};
    private static final int[] namespaces = {28180695, 28442848, 28442848, 52166966, 52166966};
    private static final long[] keys = {1L, 100L, 101L, 201L, 202L};
    private static final int[] sizes = {25, 50, 60, 389, 22};

    private static byte[] diagnosisInput(int index) throws java.io.IOException {
        File file = new File("/labmedia", records[index]);
        // Only the paired NAR desktop provisions a default tuner record.
        // Keep it out of /labmedia/coding so the vehicle shim does not
        // treat it as user input for unrelated country or WLAN controls.
        if (index == 0 && !file.exists()) file = new File("/labmedia/pq-coding");
        if (!file.exists()) return null;
        byte[] raw = new byte[sizes[index]];
        java.io.DataInputStream in = new java.io.DataInputStream(new FileInputStream(file));
        try {
            in.readFully(raw);
            if (in.read() != -1) throw new java.io.IOException("Wrong diagnosis record size");
        } finally { in.close(); }
        return raw;
    }

    private static void languageReadback(int index,Object record) throws Exception {
        Class manager = Class.forName("de.vw.mib.asl.framework.internal.framework.ServiceManager");
        Object config = field(manager,null,"configManagerDiag");
        Method languages = config.getClass().getMethod("getVariantDefinedLanguages", new Class[0]);
        languages.setAccessible(true);
        String[] list = (String[])languages.invoke(config,new Object[0]);
        StringBuffer supported = new StringBuffer("LAB-VARIANT-LANGUAGES");
        if (list!=null) for (int i=0;i<list.length;i++) supported.append(" ").append(list[i]);
        System.out.println(supported.toString());
        for (Class c=record.getClass(); c!=null; c=c.getSuperclass()) {
            try {
                Field f=c.getDeclaredField("mData");
                f.setAccessible(true);
                byte[] value=(byte[])f.get(record);
                if (value!=null) diagnosisLog(index,value);
                return;
            } catch (NoSuchFieldException missing) { }
        }
        System.out.println(markers[index].concat("-PARSED"));
    }

    private static void diagnosisLog(int index, byte[] data) {
        String digits = "0123456789ABCDEF";
        StringBuffer text = new StringBuffer(markers[index]).append("-APPLIED ");
        for (int i = 0; i < data.length; ++i)
            text.append(digits.charAt((data[i] >> 4) & 15)).append(digits.charAt(data[i] & 15));
        System.out.println(text.toString());
    }

    // JDSI queues readBuffer replies. Inspect the ASL cache once startup
    // has processed them so the log reports actual values after masking.
    private static void readback(int index) throws Exception {
        Class owner = Class.forName("de.vw.mib.asl.framework.internal.diagnosis.api.impl.DiagnosisServicesProvider");
        Class idType = Class.forName("de.vw.mib.asl.framework.internal.diagnosis.config.util.Identifier");
        java.lang.reflect.Constructor ctor = idType.getDeclaredConstructor(new Class[]{Integer.TYPE, Long.TYPE});
        ctor.setAccessible(true);
        Object id = ctor.newInstance(new Object[]{new Integer(namespaces[index]), new Long(keys[index])});
        Object services = field(owner, null, "services");
        Object api = field(services.getClass(), services, "adaptionApi");
        Object provider = field(api.getClass(), api, "diagnosisDataProvider");
        Object cache = field(provider.getClass(), provider, "mapDiagnosisIdentifier2CachedData");
        Method get = cache.getClass().getMethod("get", new Class[]{Object.class});
        get.setAccessible(true);
        Object record = get.invoke(cache, new Object[]{id});
        if (record == null) throw new IllegalStateException("Diagnosis response not cached");
        if (index >= 3) {
            languageReadback(index,record);
        } else diagnosisLog(index, (byte[])field(record.getClass().getSuperclass(), record, "mData"));
    }

    public static void main(String[] args) throws Exception {
        // StartDomainsOperation reads this once before workshop startup.
        if (new java.io.File("/labmedia/native").isFile())
            System.getProperties().put("domainTimeout", "5000");
        if (new java.io.File("/labgl/manual.sh").exists())
            ((Thread)Class.forName("TouchBridge").newInstance()).start();
        if (args.length != 1 || !"de.vw.mib.MIBMain".equals(args[0]))
            throw new IllegalArgumentException("Expected P0478T launcher");
        new TechnisatDsi().start();
        Class.forName(args[0]).getMethod("main", new Class[]{String[].class})
            .invoke(null, new Object[]{new String[0]});
    }

    private static Object field(Class type, Object instance, String name) throws Exception {
        Field f = type.getDeclaredField(name);
        f.setAccessible(true);
        return f.get(instance);
    }

    private static Object constant(Class type, String name) throws Exception {
        return type.getField(name).get(null);
    }

    // The ASL proxy is confined to its HSM thread. The lab input thread
    // uses the underlying OSGi service for the deferred shutdown request.
    private static Object service(Object context, Class service) throws Exception {
        Class bc = Class.forName("org.osgi.framework.BundleContext");
        Object ref = bc.getMethod("getServiceReference", new Class[]{String.class})
            .invoke(context, new Object[]{service.getName()});
        if (ref == null) return null;
        return bc.getMethod("getService",
            new Class[]{Class.forName("org.osgi.framework.ServiceReference")})
            .invoke(context, new Object[]{ref});
    }

    // Use the original JDSI listener. Replies go through the real ASL queue.
    private static Object listener(Object context, Class type, String registry) throws Exception {
        return listener(service(context, type), registry);
    }

    private static Object listener(Object impl, String registry) throws Exception {
        if (impl == null) return null;
        List listeners = (List)field(impl.getClass().getSuperclass(), impl, registry);
        return listeners.size() == 1 ? listeners.get(0) : null;
    }

    public void run() {
        try {
            // ASL initializes its services asynchronously after managed bundles.
            Thread.sleep(1100);
            Class startup = Class.forName("de.vw.mib.asl.framework.internal.startupv7r.AslTargetStartup");
            Class pm = Class.forName("org.dsi.ifc.powermanagement.DSIPowerManagement");
            Class pmListener = Class.forName("org.dsi.ifc.powermanagement.DSIPowerManagementListener");
            Class db = Class.forName("org.dsi.ifc.persistence.DSIPersistence");
            Class dbListener = Class.forName("org.dsi.ifc.persistence.DSIPersistenceListener");
            Class api = Class.forName("de.vw.mib.asl.framework.internal.persistence.internal.dsi.ApiPersDsi");
            Field proxy = api.getDeclaredField("mProxy");
            proxy.setAccessible(true);
            Object valid = constant(Class.forName("org.dsi.ifc.base.DSIListener"), "ATTRVALIDFLAG_VALID");
            for (int i = 0; i < 100; i++) {
                Thread.sleep(50);
                Object target = field(startup, null, "aslTargetStartupInstance");
                if (target == null || proxy.get(null) == null) continue;
                Object power = field(startup, target, "powerManagementListener");
                if (power == null) continue;
                Object services = field(startup, target, "startupServices");
                Object context = field(services.getClass(), services, "bundleContext");
                persistenceService = service(context, db);
                persistenceListener = listener(persistenceService, "allListeners");
                if (persistenceListener == null) continue;

                // Only supply a missing ignition signal. Keep the firmware's own
                // enum values and the actual three-argument listener contract.
                if (((Integer)field(startup, target, "lastKnownPowerState")).intValue() == -1) {
                    pmListener.getMethod("updatePowerManagementState",
                        new Class[]{Integer.TYPE, Integer.TYPE, Integer.TYPE})
                        .invoke(power, new Object[]{constant(pm, "POWERSTATE_ON"),
                            constant(pm, "POWEREVENT_CLAMP_15_ON"), valid});
                }
                if (!constant(pm, "POWERSTATE_ON").equals(field(startup, target, "lastKnownPowerState")))
                    throw new IllegalStateException("Power state did not reach ON");
                System.out.println("TS-POWER-ON");

                // Let ASL take its built-in defaults for a new empty volume.
                // The medium is virtual and no bytes persist to stock media.
                missingKey = constant(db, "ERRORCODE_INVALID_KEY");
                success = constant(db, "ERRORCODE_NO_ERRORS");
                for (int r = 0; r < records.length; ++r) {
                    try { overrides[r] = diagnosisInput(r); }
                    catch (java.io.IOException e) {
                        System.out.println(markers[r].concat("-ERROR"));
                        e.printStackTrace();
                    }
                }
                readReply = dbListener.getMethod("readBuffer",
                    new Class[]{Integer.TYPE, Long.TYPE, byte[].class, Integer.TYPE});
                readIntReply = dbListener.getMethod("readInt",
                    new Class[]{Integer.TYPE, Long.TYPE, Integer.TYPE, Integer.TYPE});
                if (nativeJ5 && new File("/labgl/pqclock.so").isFile()) {
                    try {
                        System.load("/labgl/pqclock.so");
                        vaultBusy();
                        vaultClock = true;
                        System.out.println("TS-VAULT-CLOCK");
                    } catch (LinkageError e) {
                        System.out.println("TS-VAULT-ERROR");
                        e.printStackTrace();
                    }
                }
                persistenceProxy = proxy.get(null);
                proxy.set(null, Proxy.newProxyInstance(db.getClassLoader(), new Class[]{db}, this));
                dbListener.getMethod("updateActiveSQLDatabaseMedium",
                    new Class[]{Integer.TYPE, Integer.TYPE})
                    .invoke(persistenceListener, new Object[]{constant(db, "MEDIUM_FLASH"), valid});
                // A second receiver subscribes after startup. Its SET_HMI_READY
                // timer expires five seconds after first view. Without a broadcast
                // it stays on the empty desktop despite successful EGL swaps.
                Thread.sleep(6700);
                for (int r = 0; r < records.length; ++r) {
                    if (overrides[r] == null) continue;
                    try { readback(r); }
                    catch (Exception e) {
                        System.out.println(markers[r].concat("-ERROR"));
                        e.printStackTrace();
                    }
                }
                Object subscribers = listener(context, pm, "allDSIServiceListeners");
                pmListener.getMethod("updatePowerManagementState",
                    new Class[]{Integer.TYPE, Integer.TYPE, Integer.TYPE})
                    .invoke(subscribers, new Object[]{constant(pm, "POWERSTATE_ON"),
                        constant(pm, "POWEREVENT_CLAMP_15_ON"), valid});
                pmListener.getMethod("updateLastOn", new Class[]{Integer.TYPE, Integer.TYPE})
                    .invoke(subscribers, new Object[]{constant(pm, "LASTON_MMI_ON"), valid});
                Thread.sleep(1000);
                if (new File("/labgl/manual.sh").exists()) {
                    ((Thread)Class.forName("DelphiVehicle").newInstance()).start();
                    vehicle();
                }
                input(context, valid);
                return;
            }
            System.out.println("TS-DSI-TIMEOUT");
        } catch (Throwable t) {
            System.out.println("TS-DSI-FAIL");
            t.printStackTrace();
        }
    }

    // P0478T's CarActivity waits in Gdna while the last PQ view and
    // flow-list selection are both undefined, even with CAR_DOMAIN_AVAILABLE.
    // Stand in for the missing J5 CarEarly record on manual guests only.
    private static void vehicle() {
        try {
            Class car = Class.forName("generated.de.vw.mib.asl.internal.car.ASLCarPropertyManager");
            Class target = Class.forName("de.vw.mib.asl.framework.internal.framework.AbstractASLTarget");
            Method publish = target.getDeclaredMethod("writeIntegerToDatapool",
                new Class[]{Integer.TYPE, Integer.TYPE});
            publish.setAccessible(true);
            publish.invoke(null, new Object[]{constant(car, "LAST_CAR_PQ_VIEW_PERSISTENCE"),
                constant(car, "LAST_CAR_PQ_VIEW_PERSISTENCE__C2_OFFROAD")});
            System.out.println("TS-PQ-VIEW-OFFROAD");
        } catch (Exception e) {
            System.out.println("TS-PQ-VIEW-ERROR");
            e.printStackTrace();
        }
    }

    private static void key(Method update, Object panel, Object valid, int code) throws Exception {
        // J9 Foundation lacks Integer.valueOf(int), so avoid compiler autoboxing.
        int hold = code == 901 ? 4000 : code == 902 ? 12000 : 160;
        if (code == 901 || code == 902) code = 78;
        Object[] event = {new Integer(13), new Integer(code), new Integer(1), new Integer(0), valid};
        update.invoke(panel, event);
        Thread.sleep(hold);
        event[2] = new Integer(0);
        update.invoke(panel, event);
    }

    private void input(Object context, Object valid) throws Exception {
        Class panelClass = Class.forName("org.dsi.ifc.keypanel.DSIKeyPanel");
        Object panel = listener(context, panelClass, "allDSIServiceListeners");
        Class handler = Class.forName("org.dsi.ifc.keypanel.DSIKeyPanelListener");
        Method update = handler.getMethod("updateKey2",
            new Class[]{Integer.TYPE, Integer.TYPE, Integer.TYPE, Integer.TYPE, Integer.TYPE});
        if (panel == null) throw new IllegalStateException("Missing key panel listener");
        if (new File("/labgl/manual.sh").exists()) {
            System.out.println("TS-KEY-READY");
            File input = new File("/tmp/miblab.key");
            while (true) {
                Thread.sleep(40);
                if (!input.exists()) continue;
                FileInputStream stream = new FileInputStream(input);
                int code = 0;
                try {
                    int ch;
                    while ((ch = stream.read()) >= '0' && ch <= '9' && code < 1000)
                        code = code * 10 + ch - '0';
                } finally {
                    stream.close();
                }
                if (code == 996) {
                    // Request the normal J5 vault operation, without
                    // manufacturing a record or a callback to ASL.
                    try {
                        if (!vaultClock) throw new IllegalStateException("No native vault clock");
                        Class db = Class.forName("org.dsi.ifc.persistence.DSIPersistence");
                        db.getMethod("flushSQLDatabase", new Class[0])
                            .invoke(persistenceService, new Object[0]);
                        System.out.println("TS-VAULT-FLUSH");
                    } catch (Exception error) {
                        System.out.println("TS-VAULT-ERROR");
                        error.printStackTrace();
                    }
                } else if (code > 0 && code < 1000) key(update, panel, valid, code);
                if (!input.delete()) throw new IllegalStateException("Cannot clear key file");
            }
        }
        System.out.println("TS-MENU-INPUT");
        key(update, panel, valid, 78);
        Thread.sleep(1800);
        System.out.println("TS-RADIO-INPUT");
        key(update, panel, valid, 15);
        Thread.sleep(1700);
        System.out.println("TS-RETURN-INPUT");
        key(update, panel, valid, 78);
        System.out.println("TS-KEYS-DONE");
    }

    public Object invoke(Object instance, Method method, Object[] args) throws Throwable {
        // Submit the original bytes once, in order, on the ASL thread.
        // This wait yields J9 to its other tasks during a vault copy.
        if (vaultClock && "writeBuffer".equals(method.getName())) {
            int ns = ((Integer)args[0]).intValue();
            long key = ((Long)args[1]).longValue();
            if ((ns == 5011 && key == 200L) || (ns == 5052 && key == 0x101000000L)) {
                int polls = 0;
                while (polls < 80 && vaultBusy() != 0) {
                    Thread.sleep(10);
                    ++polls;
                }
                if (polls == 80 && vaultBusy() != 0) System.out.println("TS-VAULT-TIMEOUT");
                if (polls > 0) {
                    StringBuffer msg = new StringBuffer("TS-VAULT-WAIT ");
                    System.out.println(msg.append(ns).append(" ").append(polls).toString());
                }
            }
        }
        // Forward before replying so the DSI proxy can match the pending key.
        Object answer = method.invoke(persistenceProxy, args);
        // WORKUNIT_BAP_PQ waits on namespace 5012, key 2000 before the
        // address book and vehicle work units can begin on this firmware.
        if ("readInt".equals(method.getName())) {
            readIntReply.invoke(persistenceListener, new Object[]{args[0], args[1], new Integer(0), missingKey});
        } else if ("readBuffer".equals(method.getName())) {
            int ns = ((Integer)args[0]).intValue();
            // The forwarded AM/FM read has a real PersMaster reply on J5.
            // Racing it with INVALID_KEY can select the default FM station.
            if (nativeJ5 && ns == 5052) return answer;
            long key = ((Long)args[1]).longValue();
            byte[] raw = null;
            for (int r = 0; r < records.length; ++r)
                if (ns == namespaces[r] && key == keys[r]) raw = overrides[r];
            readReply.invoke(persistenceListener, new Object[]{args[0], args[1],
                raw == null ? new byte[0] : raw.clone(), raw == null ? missingKey : success});
            if (++reads == 1) System.out.println("TS-PERSISTENCE-EMPTY");
        }
        return answer;
    }
}

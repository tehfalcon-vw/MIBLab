import java.io.File;
import java.io.FileInputStream;
import java.lang.reflect.Field;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;

/** P3659_2 MMX only. Supply missing car signals to existing ASL listeners.
 * The original J9 MIBMain, views, display context requests and key handlers run
 * in the stock JXE. No drawing or screen selection is implemented here.
 */
@SuppressWarnings({"rawtypes", "unchecked"})
public final class MmxStartup extends Thread {
    private static final String ASL = "de.vw.mib.asl.framework.internal.";
    private static final String POWER = "org.dsi.ifc.powermanagement.DSIPowerManagement";
    private static final Class INT = Integer.TYPE;
    private static final File input = new File("/tmp/miblab.key");

    private static Object field(Class type, Object instance, String name) throws Exception {
        Field f = type.getDeclaredField(name);
        f.setAccessible(true);
        return f.get(instance);
    }

    private static Object target(Object dispatcher, int id, String name) throws Exception {
        Method method = dispatcher.getClass().getMethod("getTarget", new Class[]{INT});
        method.setAccessible(true);
        Object value;
        try {
            value = method.invoke(dispatcher, new Object[]{new Integer(id)});
        } catch (InvocationTargetException absent) {
            // Targets are registered asynchronously during startup.
            return null;
        }
        return value != null && value.getClass().getName().endsWith(name) ? value : null;
    }

    private static void signal(Object receiver, String name, int a, int b, int c) throws Exception {
        Method method = receiver.getClass().getMethod(name, new Class[]{INT, INT, INT});
        method.setAccessible(true);
        method.invoke(receiver, new Object[]{new Integer(a), new Integer(b), new Integer(c)});
    }

    // Constants from the target keypanel interface. Physical panel 13 is the
    // front touchscreen. Deliver press and release to the firmware's own ASL.
    private static void key(Object panel, int code) throws Exception {
        int hold = code == 901 ? 4000 : code == 902 ? 12000 : 150;
        if (code == 901 || code == 902) code = 78;
        Method update = panel.getClass().getMethod("updateKey2", new Class[]{INT, INT, INT, INT, INT});
        update.setAccessible(true);
        System.out.println("MMX-KEY-".concat(Integer.toString(code)).concat("!"));
        for (int state = 1; state >= 0; --state) {
            update.invoke(panel, new Object[]{new Integer(13), new Integer(code),
                new Integer(state), new Integer(0), new Integer(1)});
            Thread.sleep(state == 1 ? hold : 150);
        }
    }

    private static int readKey() throws Exception {
        if (!input.exists()) return -1;
        FileInputStream stream = new FileInputStream(input);
        int code = 0;
        try {
            for (int i = 0; i < 6; ++i) {
                int ch = stream.read();
                if (ch == 10 || ch == 13) {
                    input.delete();
                    return code > 0 && code <= 65535 ? code : -1;
                }
                if (ch < '0' || ch > '9') return -1;
                code = 10 * code + ch - '0';
            }
            return -1;
        } finally {
            stream.close();
        }
    }

    // TargetDiagnosis.requestCoding, requestAdaptation and requestCarFuncAdap.
    // PropertyFileManager applies the stock per-record mask before readback.
    private static final String[] records = {"coding", "adaptation", "menu", "languages", "further"};
    private static final String[] markers = {"LAB-CODING", "LAB-ADAPTATION", "LAB-MENU", "LAB-LANGUAGES", "LAB-FURTHER"};
    private static final int[] namespaces = {28180695, 28442848, 28442848, 52166966, 52166966};
    private static final long[] keys = {1L, 100L, 101L, 201L, 202L};
    private static final int[] sizes = {25, 50, 60, 389, 22};

    private static byte[] diagnosisInput(int index) throws java.io.IOException {
        File file = new File("/labmedia", records[index]);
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

    // Prime the bench guest's missing persistenceTNG records through the
    // original diagnosis response before clients request them.
    private static void supplyDiagnosis(int index, byte[] raw) throws Exception {
        Class owner = Class.forName(ASL + "diagnosis.api.impl.DiagnosisServicesProvider");
        Class idType = Class.forName(ASL + "diagnosis.config.util.Identifier");
        java.lang.reflect.Constructor ctor = idType.getDeclaredConstructor(new Class[]{INT, Long.TYPE});
        ctor.setAccessible(true);
        Object ns = new Integer(namespaces[index]), key = new Long(keys[index]);
        Object id = ctor.newInstance(new Object[]{ns, key});
        for (int i = 0; i < 150; ++i) {
            if (i > 0) Thread.sleep(20);
            Object services = field(owner, null, "services");
            if (services == null) continue;
            Object api = field(services.getClass(), services, "adaptionApi");
            if (api == null) continue;
            Object provider = field(api.getClass(), api, "diagnosisDataProvider");
            if (provider == null) continue;
            Object cache = field(provider.getClass(), provider, "mapDiagnosisIdentifier2CachedData");
            Method get = cache.getClass().getMethod("get", new Class[]{Object.class});
            get.setAccessible(true);
            if (get.invoke(cache, new Object[]{id}) != null)
                throw new IllegalStateException("Diagnosis already cached");
            Method reply = provider.getClass().getDeclaredMethod("onDataRead",
                new Class[]{INT, Long.TYPE, INT, byte[].class});
            reply.setAccessible(true);
            reply.invoke(provider, new Object[]{ns, key, new Integer(0), raw.clone()});
            Object record = get.invoke(cache, new Object[]{id});
            if (record == null) throw new IllegalStateException("Diagnosis response not cached");
            if (index >= 3) {
            languageReadback(index,record);
        } else diagnosisLog(index, (byte[])field(record.getClass().getSuperclass(), record, "mData"));
            return;
        }
        throw new IllegalStateException("VW diagnosis provider timeout");
    }

    public void run() {
        try {
            Thread.sleep(2000);
            Class startup = Class.forName(ASL + "startupv7r.AslTargetStartup");
            Class pm = Class.forName(POWER);
            Class listener = Class.forName(POWER + "Listener");
            Integer valid = (Integer)Class.forName("org.dsi.ifc.base.DSIListener")
                .getField("ATTRVALIDFLAG_VALID").get(null);
            Integer on = (Integer)pm.getField("POWERSTATE_ON").get(null);
            Integer ignition = (Integer)pm.getField("POWEREVENT_CLAMP_15_ON").get(null);
            for (int i = 0; i < 150; ++i) {
                Thread.sleep(100);
                Object start = field(startup, null, "aslTargetStartupInstance");
                if (start == null) continue;
                Object power = field(startup, start, "powerManagementListener");
                if (power == null) continue;
                if (((Integer)field(startup, start, "lastKnownPowerState")).intValue() == -1) {
                    listener.getMethod("updatePowerManagementState", new Class[]{INT, INT, INT})
                        .invoke(power, new Object[]{on, ignition, valid});
                }
                if (!on.equals(field(startup, start, "lastKnownPowerState")))
                    throw new IllegalStateException("Power state did not reach ON");
                for (int r = 0; r < records.length; ++r) {
                    try {
                        byte[] raw = diagnosisInput(r);
                        if (raw != null) supplyDiagnosis(r, raw);
                    } catch (Exception e) {
                        System.out.println(markers[r].concat("-ERROR"));
                        e.printStackTrace();
                        if (e instanceof InvocationTargetException)
                            ((InvocationTargetException)e).getTargetException().printStackTrace();
                    }
                }
                Class manager = Class.forName(ASL + "framework.ServiceManager");
                Object events = field(manager, null, "eventMain");
                Object dispatcher = events.getClass().getMethod("getEventDispatcher", new Class[]{})
                    .invoke(events, new Object[]{});
                dispatch(dispatcher, on.intValue(), ignition.intValue(), valid.intValue());
                return;
            }
            throw new IllegalStateException("Startup listener timeout");
        } catch (Throwable t) {
            System.out.println("MMX-BRIDGE-FAIL");
            t.printStackTrace();
            if (t instanceof InvocationTargetException)
                ((InvocationTargetException)t).getTargetException().printStackTrace();
        }
    }

    private void dispatch(Object dispatcher, int on, int ignition, int valid) throws Exception {
        boolean manual = new File("/labgl/manual.sh").exists();
        boolean powered = false;
        boolean comfort = false;
        int menu = -1;
        for (int j = 0; manual || j < 165; ++j) {
            Thread.sleep(250);
            if (!powered) {
                Object p = target(dispatcher, 0x15e3, "AslTargetSystemPowerManagementHandling");
                if (p != null) {
                    signal(p, "dsiPowerManagementUpdatePowerManagementState", on, ignition, valid);
                    powered = true;
                    System.out.println("MMX-POWER-ON");
                }
            }
            Object d = target(dispatcher, 0x111700, "ASLDisplayManagementTarget");
            if (d != null) {
                int pending = ((Integer)field(d.getClass(), d, "pendingContextId")).intValue();
                if (pending >= 0) {
                    // performContextSwitch passes this pending ID to the absent
                    // DSIDisplayManagement. Report completion with status zero.
                    signal(d, "activeContext", pending, 0, 0);
                    System.out.println("MMX-CONTEXT-".concat(Integer.toString(pending)));
                }
            }
            if (manual && !comfort && j >= 78 && j % 4 == 2) {
                try {
                    Class bridge = Class.forName("VwComfort");
                    comfort = ((Boolean)bridge.getMethod("setupVehicle",new Class[]{Object.class})
                        .invoke(bridge.newInstance(),new Object[]{dispatcher})).booleanValue();
                    if (!comfort && j == 78) System.out.println("VW-COMFORT-WAIT");
                } catch (Throwable problem) {
                    comfort = true;
                    System.out.println("VW-COMFORT-ERROR");
                    problem.printStackTrace();
                    if (problem instanceof InvocationTargetException)
                        ((InvocationTargetException)problem).getTargetException().printStackTrace();
                }
            }
            if (j < 39) continue;
            Object panel = target(dispatcher, 0x15e1, "AslTargetSystemKeyPanelHandling");
            if (panel == null) continue;
            if (menu < 0) {
                key(panel, 78);
                menu = j;
            } else if (manual) {
                int code = readKey();
                if (code > 0) key(panel, code);
            } else if (j == menu + 33) {
                key(panel, 15);
            } else if (j == menu + 68) {
                key(panel, 78);
            }
        }
    }

    public static void main(String[] args) throws Exception {
        if (new java.io.File("/labgl/manual.sh").exists())
            ((Thread)Class.forName("TouchBridge").newInstance()).start();
        if (new File("/labgl/DelphiVehicle.class").exists())
            ((Thread)Class.forName("DelphiVehicle").newInstance()).start();
        new MmxStartup().start();
        Class.forName("de.vw.mib.MIBMain").getMethod("main", new Class[]{args.getClass()})
            .invoke(null, new Object[]{args});
    }
}

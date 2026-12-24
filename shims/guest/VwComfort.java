import java.io.File;
import java.io.FileInputStream;
import java.lang.reflect.Field;
import java.lang.reflect.Proxy;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;

/** Shared 5F comfort callbacks on P0478T, P0867D and P3659_2. */
@SuppressWarnings({"rawtypes", "unchecked"})
public final class VwComfort implements InvocationHandler {
    private static final Class INT = Integer.TYPE;
    private boolean mirrors, wipers, configured;
    private String waiting = "";
    private boolean waitFor(String name) {
        if (!name.equals(waiting)) System.out.println("VW-COMFORT-WAIT ".concat(name));
        waiting = name;
        return false;
    }
    private void configure() throws Exception {
        File menu = new File("/labmedia/menu");
        if (!menu.isFile()) {
            mirrors = wipers = new File("/labgl/MmxStartup.class").exists();
            return;
        }
        byte[] record = new byte[60];
        java.io.DataInputStream f = new java.io.DataInputStream(new FileInputStream(menu));
        try { f.readFully(record); } finally { f.close(); }
        mirrors = (record[33] & 1) != 0;
        wipers = (record[12] & 1) != 0;
    }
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
    // The two stock targets issue these exact DSICarComfort commands. Their
    // matching callbacks update the OEM data pool and the target's own state.
    private static final String COMFORT = "org.dsi.ifc.carcomfort.";
    private static final String[] settings = {
        "MirrorSyncAdjust", "MirrorLowering", "MirrorFolding",
        "WiperRainSensorOnOff", "WiperRearWiping"
    };
    private static final File saved = new File("/mnt/persist/var/fw/vwcomfort.dat");
    private final Object[] handlers = new Object[2];
    private final Object[] stockDevices = new Object[2];
    private final Object[] devices = new Object[2];
    private int flags;

    private void loadSettings() throws Exception {
        if (!saved.isFile()) return;
        FileInputStream in = new FileInputStream(saved);
        try {
            int version = in.read(), bits = in.read();
            if (version != 1 || bits < 0 || bits > 31 || in.read() != -1)
                throw new java.io.IOException("Invalid VW comfort record");
            flags = bits;
        } finally { in.close(); }
    }

    private void saveSettings(int bits) throws Exception {
        java.io.FileOutputStream out = new java.io.FileOutputStream(saved);
        try {
            out.write(new byte[]{1, (byte)bits});
        } finally { out.close(); }
        flags = bits;
        System.out.println("VW-COMFORT-SAVED-".concat(Integer.toString(bits)).concat("!"));
    }

    private void report(int index) throws Exception {
        Object owner = handlers[index < 3 ? 0 : 1];
        String callback = "dsiCarComfortUpdate".concat(settings[index]);
        Method m = owner.getClass().getMethod(callback, new Class[]{Boolean.TYPE, INT});
        m.setAccessible(true);
        m.invoke(owner, new Object[]{(flags & (1 << index)) != 0 ? Boolean.TRUE : Boolean.FALSE,
                new Integer(1)});
    }

    public synchronized Object invoke(Object proxy, Method method, Object[] args) throws Throwable {
        String name = method.getName();
        for (int i = 0; i < settings.length; i++) {
            if (!name.equals("set".concat(settings[i]))) continue;
            int mask = 1 << i;
            boolean enabled = ((Boolean)args[0]).booleanValue();
            System.out.println("VW-COMFORT-".concat(name).concat(enabled ? "-ON" : "-OFF"));
            try {
                saveSettings(enabled ? flags | mask : flags & ~mask);
            } catch (java.io.IOException failure) {
                System.out.println("VW-COMFORT-WRITE-FAILED");
                failure.printStackTrace();
            }
            report(i);
            return null;
        }
        if ("hashCode".equals(name)) return new Integer(System.identityHashCode(proxy));
        if ("equals".equals(name)) return args[0] == proxy ? Boolean.TRUE : Boolean.FALSE;
        if ("toString".equals(name)) return "MIBLab VW comfort";
        // Delegate any notification or unrelated command to its original endpoint.
        Object original = stockDevices[proxy == devices[0] ? 0 : 1];
        try {
            return method.invoke(original, args);
        } catch (InvocationTargetException failure) {
            throw failure.getTargetException();
        }
    }

    private void options(Object service, String section) throws Exception {
        Class option = Class.forName("org.dsi.ifc.global.CarViewOption");
        Class type = Class.forName(COMFORT.concat(section).concat("ViewOptions"));
        Object view = type.newInstance();
        Field[] fields = type.getDeclaredFields();
        for (int j = 0; j < fields.length; j++) {
            Field f = fields[j];
            if (f.getType() != option) continue;
            int state = 0;
            for (int i = 0; i < settings.length; i++)
                if ((i < 3 ? mirrors : wipers) && f.getName().equalsIgnoreCase(settings[i])) state = 2;
            f.setAccessible(true);
            f.set(view, option.getConstructor(new Class[]{INT, INT})
                .newInstance(new Object[]{new Integer(state), new Integer(0)}));
        }
        Class impl = service.getClass();
        Field reason = impl.getDeclaredField("deviceReason".concat(section));
        reason.setAccessible(true);
        reason.setInt(service, 0);
        Method notify = impl.getDeclaredMethod("dsiCarComfortUpdate".concat(section).concat("ViewOptions"),
                new Class[]{type, INT});
        notify.setAccessible(true);
        notify.invoke(service, new Object[]{view, new Integer(1)});
    }

    public boolean setupVehicle(Object dispatcher) throws Exception {
        if (!configured) { configure(); configured = true; }
        if (!mirrors && !wipers) return true;
        handlers[0] = target(dispatcher, 0x124f8d, "HsmTargetCarMirror");
        handlers[1] = target(dispatcher, 0x124f8f, "HsmTargetCarWipers");
        if (handlers[0] == null || handlers[1] == null) return waitFor("HsmTargetCarMirror/Wipers");
        Class type = Class.forName("de.vw.mib.asl.internal.car.srv.comfort.impl.ComfortViewOptionServiceImpl");
        Object service = field(type, null, "instance");
        if (service == null) return waitFor("ComfortViewOptionServiceImpl");
        loadSettings();
        Class api = Class.forName(COMFORT + "DSICarComfort");
        for (int i = 0; i < handlers.length; i++) {
            stockDevices[i] = field(handlers[i].getClass(), handlers[i], "dsiCarComfort");
            if (stockDevices[i] == null) return waitFor("dsiCarComfort");
            devices[i] = Proxy.newProxyInstance(api.getClassLoader(), new Class[]{api}, this);
        }
        for (int i = 0; i < handlers.length; i++) {
            Field f = handlers[i].getClass().getDeclaredField("dsiCarComfort");
            f.setAccessible(true);
            f.set(handlers[i], devices[i]);
        }
        options(service, "Mirror");
        options(service, "Wiper");
        for (int i = 0; i < settings.length; i++) if (i < 3 ? mirrors : wipers) report(i);
        System.out.println("VW-COMFORT-READY-".concat(Integer.toString(flags)).concat("!"));
        return true;
    }

}

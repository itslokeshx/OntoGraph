package demo;

public class Utils {
    public static String clean(String value) {
        return stripValue(value);
    }

    private static String stripValue(String value) {
        return value.trim();
    }
}

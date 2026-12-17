package demo;

import java.util.List;

public class DelegatingList {
    private final List<Object> delegate;
    private JsonReader fieldIn;

    public DelegatingList(List<Object> delegate, JsonReader fieldIn) {
        this.delegate = delegate;
        this.fieldIn = fieldIn;
    }

    public int indexOf(Object o) {
        return delegate.indexOf(o);
    }

    public int indexOfUntyped(Object o) {
        return unknownDelegate.indexOfUntyped(o);
    }

    public void badStatic() {
        Value.newBuilder();
    }

    public void readParam(JsonReader in) {
        in.nextNull();
    }

    public void readLocal() {
        JsonReader in;
        in.nextNull();
    }

    public void readNew() {
        var in = new JsonReader();
        in.nextNull();
    }

    public void readField() {
        fieldIn.nextNull();
    }

    public void helper() {
    }

    public static void staticHelper() {
    }

    public void selfCalls() {
        this.helper();
        DelegatingList.staticHelper();
    }

    public void callSamePackage() {
        PackageSibling.ping();
    }
}

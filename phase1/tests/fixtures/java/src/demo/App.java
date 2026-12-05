package demo;

import demo.Utils;
import java.util.List;

public class App {
    public App() {
    }

    public String handle(String req) {
        String cleaned = Utils.clean(req);
        sharedOp(cleaned);
        externalApi(cleaned);
        return this.finish(cleaned);
    }

    private String finish(String text) {
        return text;
    }
}

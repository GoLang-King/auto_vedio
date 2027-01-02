import { version } from "../package.json";

export const releaseLabel = `V${version.replace(/\.0$/, "")}`;

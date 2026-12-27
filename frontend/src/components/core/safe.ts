// Local desktop text is rendered as text by React, never as HTML.
export function safe(value?:string){
  return typeof value==="string" ? value : "";
}

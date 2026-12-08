// Deploy with --no-verify-jwt: validation is explicit against Supabase Auth below.
// Never trust a client-supplied user ID, approval flag or admin API key.
const headers={"Access-Control-Allow-Origin":"*","Access-Control-Allow-Headers":"authorization,apikey,content-type,x-client-info","Access-Control-Allow-Methods":"POST,OPTIONS","Cache-Control":"no-store"};
const reply=(data:unknown,status=200)=>new Response(JSON.stringify(data),{status,headers:{...headers,"Content-Type":"application/json"}});
Deno.serve(async(req:Request)=>{
  if(req.method==="OPTIONS")return new Response(null,{status:204,headers});
  if(req.method!=="POST")return reply({error:"Use POST"},405);
  const authorization=req.headers.get("Authorization")||"";
  if(!authorization.startsWith("Bearer "))return reply({error:"Authentication required"},401);
  const project=Deno.env.get("SUPABASE_URL")!,anon=Deno.env.get("SUPABASE_ANON_KEY")!;
  try{
    if(Number(req.headers.get("Content-Length")||0)>55000)return reply({error:"Batch too large"},413);
    const raw=await req.text();if(new TextEncoder().encode(raw).length>55000)return reply({error:"Batch too large"},413);
    const body=JSON.parse(raw);
    const auth=await fetch(project+"/auth/v1/user",{headers:{apikey:anon,Authorization:authorization},signal:AbortSignal.timeout(10000)});
    if(!auth.ok)return reply({error:"Session expired"},401);
    const action=body.action==="withdraw"?"withdraw_tower_contributions":"submit_tower_batch";
    if(action==="submit_tower_batch"&&(!Array.isArray(body.rows)||body.rows.length>64||body.consentVersion!==1))return reply({error:"Invalid batch"},400);
    const payload=action==="withdraw_tower_contributions"?{}:{p_rows:body.rows,p_nonce:body.nonce,p_consent_version:1};
    const result=await fetch(project+"/rest/v1/rpc/"+action,{method:"POST",headers:{apikey:anon,Authorization:authorization,"Content-Type":"application/json"},body:JSON.stringify(payload),signal:AbortSignal.timeout(15000)});
    if(!result.ok)return reply({error:result.status===429?"Try later":"Batch was not accepted"},result.status===429?429:400);
    return reply(await result.json());
  }catch{return reply({error:"Upload unavailable; the app can retry later"},503);}
});

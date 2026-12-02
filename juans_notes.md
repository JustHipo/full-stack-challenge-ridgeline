you should read this document at the beginning and end of each phase, and adjust accordingly. 

we'll be building a python 3.12 service
it says no ui necessary but we do need to record a demo so we would like to build a simple ui (no framework) using FastAPI because it comes with a prebuilt UI and we can create a small page that allows us to view the data and execute queries in a simple way without having to do everything manually. keep it simple but comprehensive to see everything we should have to check throughout the challenge at the end when we buildthe demo. 

we must mantain a human in the loop for approvals, and there will be a backup approver unless you're the VP. the vp has no backup. 

we will be using contract price when it's valid today, otherwise list price. 

stock has a failure built in, which we must manage accordingly. we will have it working this way: calls have a timeout, backoff and retries. the calls wont ever be blocked, but they will be flagged as stock unavaibabble or unreachable. 

the approval rules must be in a config file. it must be configurable later on by ridgeline on prod. 

during dev, we'll be leaving many thing sout of scope, basically anything unnecesary (notificacions, automated emails, secure login, etc. 

)


as for login, we'll have a header with a user ID that crosses against the table provided, but it must be later on adaptable with the same contract to ridgeline's user acces list. 

the money will be managed with complete values, but for the deliverables we're asked to truncate to two decimals. 

for further information ont he deliverables go see the notion:

https://fullstacklabs.notion.site/FDE-Application-Platform-3f9cde61e5fc80b9880ac6dfd9f9f633?pvs=143


stubs:

the previously mentioned, plus that the user auth wont have a login, just a comparison against the table, the stock api is the mock but the same contract must work in prod, you must add any stubbed decision as a plan for prod on the expected document and such. 

after developing any pair of phases remember giving me the url and commands to run teh services and check everything, and teh links i should follow to go to the different queries. 
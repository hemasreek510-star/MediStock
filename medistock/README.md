# MediStock
## Run locally (demo mode, no AWS needed)
pip install -r requirements.txt && python app.py   -> http://localhost:5000
Demo logins: admin / admin123 (can delete), staff / staff123. Sample medicines are created automatically.
## Run on AWS EC2
1. Attach an IAM role to the EC2 instance with dynamodb:* on the 2 tables and sns:Publish on the topic.
2. export USE_AWS=1 AWS_REGION=us-east-1 SECRET_KEY=<random>
3. python app.py init-aws   (creates tables + SNS topic; prints the ARN)
4. Subscribe your email to the topic in the SNS console and confirm it.
5. export SNS_TOPIC_ARN=<arn> && python app.py   (open port 5000 in the security group)
